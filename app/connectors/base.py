"""Abstract base for marketing platform connectors.

Add a new platform (Klaviyo, HubSpot, Mailchimp) by subclassing
MarketingConnector and implementing the three methods.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ContactPayload:
    """Normalized contact data passed to any connector."""
    email: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    custom_fields: dict[str, str] = field(default_factory=dict)


@dataclass
class PushResult:
    """Outcome of a push operation."""
    success: bool
    contacts_processed: int
    contacts_created: int = 0
    contacts_updated: int = 0
    contacts_failed: int = 0
    error_message: Optional[str] = None
    raw_response: Optional[dict] = None


class MarketingConnector(ABC):
    """Abstract contract for all marketing platform integrations."""

    name: str = "abstract"

    @abstractmethod
    def push_contacts(
        self,
        contacts: list[ContactPayload],
        tag: Optional[str] = None,
        list_id: Optional[str] = None,
    ) -> PushResult:
        """Create or update contacts on the platform. Optionally tag/list them."""

    @abstractmethod
    def list_tags(self) -> list[dict]:
        """Return available tags as [{'id': ..., 'name': ...}, ...]."""

    @abstractmethod
    def list_lists(self) -> list[dict]:
        """Return available lists as [{'id': ..., 'name': ...}, ...]."""

    @abstractmethod
    def health_check(self) -> tuple[bool, str]:
        """Return (ok, message). Used by /healthz endpoint."""
