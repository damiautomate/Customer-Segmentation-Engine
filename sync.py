#!/usr/bin/env python3
"""Cron entry point for the Zoho → PostgreSQL sync.

Run from the project root:
    python sync.py

Add to crontab:
    0 */4 * * * cd /path/to/project && /path/to/venv/bin/python sync.py >> logs/sync.log 2>&1
"""
from __future__ import annotations

import logging
import sys

from app import create_app
from app.config import Config
from app.zoho import ZohoInvoiceClient, run_sync


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger = logging.getLogger("sync")

    cfg = Config.from_env()
    if not cfg.zoho_ready():
        logger.error("Zoho credentials are not configured. See .env.example.")
        return 1

    app = create_app(cfg)
    with app.app_context():
        client = ZohoInvoiceClient(
            dc=cfg.ZOHO_DC,
            client_id=cfg.ZOHO_CLIENT_ID,
            client_secret=cfg.ZOHO_CLIENT_SECRET,
            refresh_token=cfg.ZOHO_REFRESH_TOKEN,
            org_id=cfg.ZOHO_ORG_ID,
            page_sleep_seconds=cfg.SYNC_PAGE_SLEEP_SECONDS,
        )

        try:
            log_row = run_sync(client, historical_days=cfg.SYNC_HISTORICAL_DAYS)
        except Exception:
            logger.exception("Sync failed with exception")
            return 2

        logger.info(
            "Sync %s — customers=%d products=%d invoices=%d",
            log_row.status,
            log_row.customers_synced,
            log_row.products_synced,
            log_row.invoices_synced,
        )
        return 0 if log_row.status == "success" else 2


if __name__ == "__main__":
    sys.exit(main())
