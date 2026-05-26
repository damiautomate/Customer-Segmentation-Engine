"""Zoho Invoice API client.

Handles OAuth2 access-token refresh, paginated requests, and rate-limit throttling.
The refresh token is long-lived; the access token is refreshed automatically.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Iterator, Optional

import requests

logger = logging.getLogger(__name__)


class ZohoAuthError(Exception):
    """Raised when authentication with Zoho fails."""


class ZohoAPIError(Exception):
    """Raised when a Zoho API request fails after retries."""


class ZohoInvoiceClient:
    """Thin wrapper around the Zoho Invoice v3 API.

    Usage:
        client = ZohoInvoiceClient(dc="com", client_id=..., client_secret=...,
                                    refresh_token=..., org_id=...)
        for customer in client.iter_contacts():
            ...
    """

    def __init__(
        self,
        dc: str,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        org_id: str,
        page_sleep_seconds: float = 0.7,
        timeout: int = 30,
    ):
        self.dc = dc.lstrip(".")
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.org_id = org_id
        self.page_sleep_seconds = page_sleep_seconds
        self.timeout = timeout

        self.base_url = f"https://www.zohoapis.{self.dc}/invoice/v3"
        self.auth_url = f"https://accounts.zoho.{self.dc}/oauth/v2/token"

        self._access_token: Optional[str] = None
        self._access_token_expires_at: datetime = datetime.min

    # ---------- Authentication ----------
    def _refresh_access_token(self) -> None:
        """Mint a fresh access token from the refresh token (lasts ~1 hour)."""
        logger.info("Refreshing Zoho access token")
        try:
            response = requests.post(
                self.auth_url,
                data={
                    "refresh_token": self.refresh_token,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "refresh_token",
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise ZohoAuthError(f"Failed to reach Zoho auth endpoint: {exc}") from exc

        payload = response.json()
        if "access_token" not in payload:
            raise ZohoAuthError(f"Zoho auth response missing access_token: {payload}")

        self._access_token = payload["access_token"]
        # Refresh 5 minutes before expiry to be safe
        expires_in = int(payload.get("expires_in", 3600))
        self._access_token_expires_at = datetime.utcnow() + timedelta(seconds=expires_in - 300)
        logger.info("Zoho access token refreshed; valid until %s", self._access_token_expires_at)

    def _ensure_token(self) -> str:
        if not self._access_token or datetime.utcnow() >= self._access_token_expires_at:
            self._refresh_access_token()
        return self._access_token  # type: ignore[return-value]

    # ---------- HTTP ----------
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Zoho-oauthtoken {self._ensure_token()}",
        }

    def _get(self, path: str, params: Optional[dict] = None, retries: int = 3) -> dict:
        url = f"{self.base_url}{path}"
        params = {**(params or {}), "organization_id": self.org_id}

        attempt = 0
        backoff = 1.0
        while True:
            attempt += 1
            try:
                response = requests.get(
                    url, headers=self._headers(), params=params, timeout=self.timeout
                )
            except requests.RequestException as exc:
                if attempt >= retries:
                    raise ZohoAPIError(f"Network error after {retries} attempts: {exc}") from exc
                logger.warning("Network error (attempt %d): %s — retrying", attempt, exc)
                time.sleep(backoff)
                backoff *= 2
                continue

            # Rate limited: 100 req/min per org
            if response.status_code == 429:
                if attempt >= retries:
                    raise ZohoAPIError("Rate limit exceeded; giving up after retries")
                wait = float(response.headers.get("Retry-After", 60))
                logger.warning("Rate limited by Zoho; sleeping %.1fs", wait)
                time.sleep(wait)
                continue

            # Token expired mid-flight
            if response.status_code == 401 and attempt < retries:
                logger.info("Got 401 — forcing token refresh")
                self._access_token = None
                continue

            if response.status_code >= 400:
                raise ZohoAPIError(
                    f"GET {path} → {response.status_code}: {response.text[:500]}"
                )

            return response.json()

    # ---------- Iterators ----------
    def _paginate(self, path: str, list_key: str,
                  params: Optional[dict] = None) -> Iterator[dict]:
        """Yield each record from a paginated endpoint."""
        page = 1
        per_page = 200
        while True:
            page_params = {**(params or {}), "page": page, "per_page": per_page}
            data = self._get(path, page_params)
            items = data.get(list_key, [])
            for item in items:
                yield item

            page_context = data.get("page_context", {})
            has_more = page_context.get("has_more_page", False)
            if not has_more or not items:
                break

            page += 1
            time.sleep(self.page_sleep_seconds)

    def iter_contacts(self, modified_after: Optional[datetime] = None) -> Iterator[dict]:
        """Iterate all contacts (customers).

        modified_after: ISO timestamp to fetch only recently changed contacts.
        """
        params: dict[str, Any] = {}
        if modified_after:
            params["last_modified_time"] = modified_after.strftime("%Y-%m-%dT%H:%M:%S%z") or \
                modified_after.isoformat()
        yield from self._paginate("/contacts", "contacts", params)

    def get_contact(self, contact_id: str) -> dict:
        """Fetch full contact detail (includes address, etc.)."""
        data = self._get(f"/contacts/{contact_id}")
        return data.get("contact", {})

    def iter_items(self, modified_after: Optional[datetime] = None) -> Iterator[dict]:
        """Iterate all products/items."""
        params: dict[str, Any] = {}
        if modified_after:
            params["last_modified_time"] = modified_after.isoformat()
        yield from self._paginate("/items", "items", params)

    def iter_invoices(self, modified_after: Optional[datetime] = None,
                      since_date: Optional[datetime] = None) -> Iterator[dict]:
        """Iterate invoices (summary only — line items must be fetched per invoice)."""
        params: dict[str, Any] = {}
        if modified_after:
            params["last_modified_time"] = modified_after.isoformat()
        if since_date:
            params["date_start"] = since_date.strftime("%Y-%m-%d")
        yield from self._paginate("/invoices", "invoices", params)

    def get_invoice(self, invoice_id: str) -> dict:
        """Fetch full invoice with line items."""
        data = self._get(f"/invoices/{invoice_id}")
        return data.get("invoice", {})
