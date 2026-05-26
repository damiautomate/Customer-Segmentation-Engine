"""ActiveCampaign connector.

Uses the Bulk Contact Importer API for efficient mass contact creation/update.
Docs: https://developers.activecampaign.com/reference/import-contacts
"""
from __future__ import annotations

import logging
from typing import Optional

import requests

from .base import ContactPayload, MarketingConnector, PushResult

logger = logging.getLogger(__name__)


class ActiveCampaignConnector(MarketingConnector):
    name = "activecampaign"

    def __init__(self, api_url: str, api_key: str, timeout: int = 30):
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Api-Token": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    # ---------- Push ----------
    def push_contacts(
        self,
        contacts: list[ContactPayload],
        tag: Optional[str] = None,
        list_id: Optional[str] = None,
    ) -> PushResult:
        """Bulk-create contacts via /api/3/import/bulk_import.

        ActiveCampaign accepts up to 250 contacts per call; we batch automatically.
        """
        if not contacts:
            return PushResult(success=True, contacts_processed=0)

        total_created = 0
        total_updated = 0
        total_failed = 0
        last_response: Optional[dict] = None

        BATCH_SIZE = 250
        for start in range(0, len(contacts), BATCH_SIZE):
            batch = contacts[start:start + BATCH_SIZE]
            payload = self._build_bulk_payload(batch, tag=tag, list_id=list_id)

            url = f"{self.api_url}/api/3/import/bulk_import"
            try:
                response = requests.post(
                    url,
                    headers=self._headers(),
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                logger.exception("Bulk import network error")
                return PushResult(
                    success=False,
                    contacts_processed=start,
                    contacts_created=total_created,
                    contacts_updated=total_updated,
                    contacts_failed=len(contacts) - start,
                    error_message=f"Network error: {exc}",
                )

            try:
                data = response.json()
            except ValueError:
                data = {"raw": response.text[:500]}
            last_response = data

            if response.status_code >= 400:
                return PushResult(
                    success=False,
                    contacts_processed=start + len(batch),
                    contacts_created=total_created,
                    contacts_updated=total_updated,
                    contacts_failed=len(batch) + total_failed,
                    error_message=f"HTTP {response.status_code}: {response.text[:300]}",
                    raw_response=data,
                )

            # AC returns success/failure counts in `Success`, `failure`
            total_created += int(data.get("Success", 0))
            total_updated += int(data.get("queued_contacts", 0))
            total_failed += int(data.get("failure", 0))

        return PushResult(
            success=True,
            contacts_processed=len(contacts),
            contacts_created=total_created,
            contacts_updated=total_updated,
            contacts_failed=total_failed,
            raw_response=last_response,
        )

    def _build_bulk_payload(
        self, batch: list[ContactPayload],
        tag: Optional[str], list_id: Optional[str],
    ) -> dict:
        contacts_json = []
        for c in batch:
            entry: dict = {"email": c.email}
            if c.first_name:
                entry["first_name"] = c.first_name
            if c.last_name:
                entry["last_name"] = c.last_name
            if c.phone:
                entry["phone"] = c.phone
            if c.custom_fields:
                entry["fields"] = [
                    {"id": k, "value": v} for k, v in c.custom_fields.items()
                ]
            if tag:
                entry["tags"] = [tag]
            if list_id:
                entry["subscribe"] = [{"listid": list_id}]
            contacts_json.append(entry)

        return {"contacts": contacts_json}

    # ---------- Tags / Lists ----------
    def list_tags(self) -> list[dict]:
        url = f"{self.api_url}/api/3/tags"
        try:
            response = requests.get(url, headers=self._headers(),
                                    params={"limit": 100}, timeout=self.timeout)
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("Failed to fetch AC tags: %s", exc)
            return []

        data = response.json()
        return [{"id": str(t["id"]), "name": t.get("tag", "")}
                for t in data.get("tags", [])]

    def list_lists(self) -> list[dict]:
        url = f"{self.api_url}/api/3/lists"
        try:
            response = requests.get(url, headers=self._headers(),
                                    params={"limit": 100}, timeout=self.timeout)
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("Failed to fetch AC lists: %s", exc)
            return []

        data = response.json()
        return [{"id": str(l["id"]), "name": l.get("name", "")}
                for l in data.get("lists", [])]

    def health_check(self) -> tuple[bool, str]:
        """Simple connectivity test."""
        url = f"{self.api_url}/api/3/users/me"
        try:
            response = requests.get(url, headers=self._headers(), timeout=10)
            if response.status_code == 200:
                return True, "ActiveCampaign reachable"
            return False, f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            return False, str(exc)
