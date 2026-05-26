"""Application configuration loaded from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    """Validated runtime configuration."""

    # Flask
    SECRET_KEY: str
    FLASK_ENV: str

    # Database
    DATABASE_URL: str
    SQLALCHEMY_DATABASE_URI: str
    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False

    # Zoho
    ZOHO_DC: str = "com"
    ZOHO_CLIENT_ID: str = ""
    ZOHO_CLIENT_SECRET: str = ""
    ZOHO_REFRESH_TOKEN: str = ""
    ZOHO_ORG_ID: str = ""

    # ActiveCampaign
    ACTIVECAMPAIGN_API_URL: str = ""
    ACTIVECAMPAIGN_API_KEY: str = ""

    # Sync tuning
    SYNC_HISTORICAL_DAYS: int = 1095
    SYNC_PAGE_SLEEP_SECONDS: float = 0.7

    @classmethod
    def from_env(cls) -> "Config":
        db_url = os.getenv("DATABASE_URL", "")
        if not db_url:
            raise RuntimeError("DATABASE_URL is required (see .env.example)")

        return cls(
            SECRET_KEY=os.getenv("SECRET_KEY", "dev-secret-change-me"),
            FLASK_ENV=os.getenv("FLASK_ENV", "production"),
            DATABASE_URL=db_url,
            SQLALCHEMY_DATABASE_URI=db_url,
            ZOHO_DC=os.getenv("ZOHO_DC", "com"),
            ZOHO_CLIENT_ID=os.getenv("ZOHO_CLIENT_ID", ""),
            ZOHO_CLIENT_SECRET=os.getenv("ZOHO_CLIENT_SECRET", ""),
            ZOHO_REFRESH_TOKEN=os.getenv("ZOHO_REFRESH_TOKEN", ""),
            ZOHO_ORG_ID=os.getenv("ZOHO_ORG_ID", ""),
            ACTIVECAMPAIGN_API_URL=os.getenv("ACTIVECAMPAIGN_API_URL", ""),
            ACTIVECAMPAIGN_API_KEY=os.getenv("ACTIVECAMPAIGN_API_KEY", ""),
            SYNC_HISTORICAL_DAYS=int(os.getenv("SYNC_HISTORICAL_DAYS", "1095")),
            SYNC_PAGE_SLEEP_SECONDS=float(os.getenv("SYNC_PAGE_SLEEP_SECONDS", "0.7")),
        )

    def zoho_ready(self) -> bool:
        return all([
            self.ZOHO_CLIENT_ID,
            self.ZOHO_CLIENT_SECRET,
            self.ZOHO_REFRESH_TOKEN,
            self.ZOHO_ORG_ID,
        ])

    def activecampaign_ready(self) -> bool:
        return bool(self.ACTIVECAMPAIGN_API_URL and self.ACTIVECAMPAIGN_API_KEY)
