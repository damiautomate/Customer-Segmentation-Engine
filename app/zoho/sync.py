"""Synchronization logic: Zoho Invoice → PostgreSQL.

The sync is idempotent — every record is upserted by its Zoho ID. First run
imports historical data; subsequent runs pull only records modified since
the last successful sync.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..models import (
    db, Customer, Product, Invoice, InvoiceLineItem, SyncLog
)
from .client import ZohoInvoiceClient

logger = logging.getLogger(__name__)


# ---------- Helpers ----------
def _parse_decimal(value) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _parse_date(value: Optional[str]):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _parse_datetime(value: Optional[str]):
    if not value:
        return None
    # Zoho returns ISO-ish: '2024-05-26T12:34:56+0000'
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=None)
        except (ValueError, TypeError):
            continue
    return None


def _last_successful_sync() -> Optional[datetime]:
    """Return the started_at of the last successful sync, or None."""
    stmt = (
        select(SyncLog)
        .where(SyncLog.status == "success")
        .order_by(SyncLog.started_at.desc())
        .limit(1)
    )
    row = db.session.execute(stmt).scalar_one_or_none()
    return row.started_at if row else None


# ---------- Upsert helpers ----------
def _upsert_customer(payload: dict) -> int:
    """Insert or update a customer; returns the local customer id."""
    stmt = pg_insert(Customer).values(
        zoho_customer_id=payload["contact_id"],
        name=payload.get("contact_name") or payload.get("company_name"),
        email=payload.get("email"),
        phone=payload.get("phone") or payload.get("mobile"),
        company=payload.get("company_name"),
        city=payload.get("billing_city") or payload.get("city"),
        state=payload.get("billing_state") or payload.get("state"),
        country=payload.get("billing_country") or payload.get("country"),
        zoho_created_at=_parse_datetime(payload.get("created_time")),
    ).on_conflict_do_update(
        index_elements=["zoho_customer_id"],
        set_={
            "name": payload.get("contact_name") or payload.get("company_name"),
            "email": payload.get("email"),
            "phone": payload.get("phone") or payload.get("mobile"),
            "company": payload.get("company_name"),
            "city": payload.get("billing_city") or payload.get("city"),
            "state": payload.get("billing_state") or payload.get("state"),
            "country": payload.get("billing_country") or payload.get("country"),
        },
    ).returning(Customer.id)
    result = db.session.execute(stmt).scalar_one()
    return result


def _upsert_product(payload: dict) -> int:
    stmt = pg_insert(Product).values(
        zoho_item_id=payload["item_id"],
        name=payload.get("name"),
        description=payload.get("description"),
        rate=_parse_decimal(payload.get("rate")),
        product_type=payload.get("product_type") or payload.get("item_type"),
        status=payload.get("status"),
    ).on_conflict_do_update(
        index_elements=["zoho_item_id"],
        set_={
            "name": payload.get("name"),
            "description": payload.get("description"),
            "rate": _parse_decimal(payload.get("rate")),
            "product_type": payload.get("product_type") or payload.get("item_type"),
            "status": payload.get("status"),
        },
    ).returning(Product.id)
    return db.session.execute(stmt).scalar_one()


def _upsert_invoice(payload: dict, customer_local_id: Optional[int]) -> int:
    stmt = pg_insert(Invoice).values(
        zoho_invoice_id=payload["invoice_id"],
        customer_id=customer_local_id,
        invoice_number=payload.get("invoice_number"),
        invoice_date=_parse_date(payload.get("date")),
        due_date=_parse_date(payload.get("due_date")),
        status=payload.get("status"),
        total=_parse_decimal(payload.get("total")),
        balance=_parse_decimal(payload.get("balance")),
    ).on_conflict_do_update(
        index_elements=["zoho_invoice_id"],
        set_={
            "customer_id": customer_local_id,
            "invoice_number": payload.get("invoice_number"),
            "invoice_date": _parse_date(payload.get("date")),
            "due_date": _parse_date(payload.get("due_date")),
            "status": payload.get("status"),
            "total": _parse_decimal(payload.get("total")),
            "balance": _parse_decimal(payload.get("balance")),
        },
    ).returning(Invoice.id)
    return db.session.execute(stmt).scalar_one()


def _replace_line_items(invoice_local_id: int, line_items: list[dict]) -> None:
    """Delete + insert line items for an invoice (simplest correct approach)."""
    db.session.query(InvoiceLineItem).filter_by(invoice_id=invoice_local_id).delete()

    # Look up product local ids by zoho_item_id
    product_map: dict[str, int] = {}
    if line_items:
        zoho_item_ids = [li.get("item_id") for li in line_items if li.get("item_id")]
        if zoho_item_ids:
            rows = db.session.execute(
                select(Product.id, Product.zoho_item_id)
                .where(Product.zoho_item_id.in_(zoho_item_ids))
            ).all()
            product_map = {r.zoho_item_id: r.id for r in rows}

    for li in line_items:
        db.session.add(InvoiceLineItem(
            zoho_line_id=li.get("line_item_id"),
            invoice_id=invoice_local_id,
            product_id=product_map.get(li.get("item_id")),
            name=li.get("name"),
            quantity=_parse_decimal(li.get("quantity")),
            rate=_parse_decimal(li.get("rate")),
            amount=_parse_decimal(li.get("item_total") or li.get("amount")),
        ))


# ---------- Main sync entry ----------
def run_sync(client: ZohoInvoiceClient, historical_days: int = 1095) -> SyncLog:
    """Run a full sync pass. Returns the SyncLog row."""
    log_row = SyncLog(started_at=datetime.utcnow(), status="running")
    db.session.add(log_row)
    db.session.commit()

    try:
        last = _last_successful_sync()
        modified_after = last - timedelta(minutes=5) if last else None
        since_date = (
            None if last
            else datetime.utcnow() - timedelta(days=historical_days)
        )

        if modified_after:
            logger.info("Incremental sync since %s", modified_after)
        else:
            logger.info("Initial historical sync from %s", since_date)

        # ---- 1. Customers ----
        # We need to fetch full contact detail to get billing address.
        # Use list endpoint to discover, then per-contact fetch for full data.
        zoho_to_local_customer: dict[str, int] = {}
        customer_count = 0
        for contact_summary in client.iter_contacts(modified_after=modified_after):
            full = client.get_contact(contact_summary["contact_id"])
            local_id = _upsert_customer(full)
            zoho_to_local_customer[full["contact_id"]] = local_id
            customer_count += 1
            if customer_count % 50 == 0:
                db.session.commit()
                logger.info("Customers synced: %d", customer_count)
        db.session.commit()
        log_row.customers_synced = customer_count
        logger.info("Customers synced (total): %d", customer_count)

        # ---- 2. Products ----
        product_count = 0
        for item in client.iter_items(modified_after=modified_after):
            _upsert_product(item)
            product_count += 1
            if product_count % 100 == 0:
                db.session.commit()
        db.session.commit()
        log_row.products_synced = product_count
        logger.info("Products synced: %d", product_count)

        # ---- 3. Invoices + line items ----
        invoice_count = 0
        for inv_summary in client.iter_invoices(
            modified_after=modified_after, since_date=since_date
        ):
            full_inv = client.get_invoice(inv_summary["invoice_id"])

            # Resolve local customer id
            customer_zoho_id = full_inv.get("customer_id")
            customer_local_id = zoho_to_local_customer.get(customer_zoho_id)
            if customer_local_id is None and customer_zoho_id:
                row = db.session.execute(
                    select(Customer.id).where(Customer.zoho_customer_id == customer_zoho_id)
                ).scalar_one_or_none()
                customer_local_id = row

            invoice_local_id = _upsert_invoice(full_inv, customer_local_id)
            _replace_line_items(invoice_local_id, full_inv.get("line_items", []))

            invoice_count += 1
            if invoice_count % 25 == 0:
                db.session.commit()
                logger.info("Invoices synced: %d", invoice_count)

        db.session.commit()
        log_row.invoices_synced = invoice_count

        log_row.status = "success"
        log_row.finished_at = datetime.utcnow()
        db.session.commit()
        logger.info(
            "Sync complete: %d customers, %d products, %d invoices",
            customer_count, product_count, invoice_count,
        )

    except Exception as exc:
        logger.exception("Sync failed")
        db.session.rollback()
        log_row.status = "failed"
        log_row.error_message = str(exc)[:1000]
        log_row.finished_at = datetime.utcnow()
        db.session.add(log_row)
        db.session.commit()
        raise

    return log_row
