"""Marketing platform connectors (ActiveCampaign, Klaviyo, etc.)."""
from .base import MarketingConnector, ContactPayload, PushResult
from .activecampaign import ActiveCampaignConnector

__all__ = ["MarketingConnector", "ContactPayload", "PushResult", "ActiveCampaignConnector"]
