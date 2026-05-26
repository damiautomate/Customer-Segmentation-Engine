"""Smart segmentation queries.

These are pre-built advanced queries that go beyond what filter combinations
can express:

1. bought_x_last_year_not_this_year — Win-back targeting
2. bought_x_never_bought_y         — Cross-sell targeting
3. overdue_for_reorder             — Reorder reminders
4. declining_purchase_behavior     — Churn risk

Each function returns the same shape as filters.execute_with_summary().
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import and_, distinct, func, select, text

from ..models import db, Customer, Invoice, InvoiceLineItem
from .filters import CLOSED_STATUS, row_to_dict


SMART_QUERIES = [
    {
        "key": "bought_x_last_year_not_this_year",
        "name": "Bought X last year, not this year",
        "description": "Customers who purchased a product last year but haven't this year. Strong win-back targets.",
        "params": [
            {"key": "product_name", "label": "Product name", "type": "text", "required": True},
        ],
    },
    {
        "key": "bought_x_never_bought_y",
        "name": "Bought X, never bought Y",
        "description": "Cross-sell candidates: bought one product but never another.",
        "params": [
            {"key": "product_x", "label": "Bought (X)", "type": "text", "required": True},
            {"key": "product_y", "label": "Never bought (Y)", "type": "text", "required": True},
        ],
    },
    {
        "key": "overdue_for_reorder",
        "name": "Overdue for reorder",
        "description": "Customers whose typical reorder window has passed.",
        "params": [
            {"key": "days_overdue", "label": "Days since last order ≥", "type": "number",
             "default": 120, "required": True},
            {"key": "min_orders", "label": "Min total orders", "type": "number", "default": 2},
        ],
    },
    {
        "key": "declining_purchase_behavior",
        "name": "Declining purchase behavior",
        "description": "Customers whose YoY revenue dropped sharply — churn risk.",
        "params": [
            {"key": "min_decline_pct", "label": "Min decline %", "type": "number",
             "default": 30, "required": True},
            {"key": "min_last_year_revenue", "label": "Min last-year revenue",
             "type": "number", "default": 100},
        ],
    },
]


# ---------- 1. Bought X last year, not this year ----------
def _bought_x_last_year_not_this_year(product_name: str, limit: int = 50, offset: int = 0):
    today = date.today()
    this_year_start = date(today.year, 1, 1)
    last_year_start = date(today.year - 1, 1, 1)
    last_year_end = date(today.year - 1, 12, 31)

    bought_last_year_subq = (
        select(distinct(Invoice.customer_id).label("customer_id"))
        .join(InvoiceLineItem, InvoiceLineItem.invoice_id == Invoice.id)
        .where(Invoice.status == CLOSED_STATUS)
        .where(Invoice.invoice_date.between(last_year_start, last_year_end))
        .where(InvoiceLineItem.name.ilike(f"%{product_name}%"))
    ).subquery()

    bought_this_year_subq = (
        select(distinct(Invoice.customer_id).label("customer_id"))
        .join(InvoiceLineItem, InvoiceLineItem.invoice_id == Invoice.id)
        .where(Invoice.status == CLOSED_STATUS)
        .where(Invoice.invoice_date >= this_year_start)
        .where(InvoiceLineItem.name.ilike(f"%{product_name}%"))
    ).subquery()

    target_ids = (
        select(bought_last_year_subq.c.customer_id)
        .where(bought_last_year_subq.c.customer_id.notin_(
            select(bought_this_year_subq.c.customer_id)
        ))
    ).subquery()

    return _aggregate_customers(target_ids, limit, offset)


# ---------- 2. Bought X, never bought Y ----------
def _bought_x_never_bought_y(product_x: str, product_y: str,
                              limit: int = 50, offset: int = 0):
    bought_x_subq = (
        select(distinct(Invoice.customer_id).label("customer_id"))
        .join(InvoiceLineItem, InvoiceLineItem.invoice_id == Invoice.id)
        .where(Invoice.status == CLOSED_STATUS)
        .where(InvoiceLineItem.name.ilike(f"%{product_x}%"))
    ).subquery()

    bought_y_subq = (
        select(distinct(Invoice.customer_id).label("customer_id"))
        .join(InvoiceLineItem, InvoiceLineItem.invoice_id == Invoice.id)
        .where(Invoice.status == CLOSED_STATUS)
        .where(InvoiceLineItem.name.ilike(f"%{product_y}%"))
    ).subquery()

    target_ids = (
        select(bought_x_subq.c.customer_id)
        .where(bought_x_subq.c.customer_id.notin_(
            select(bought_y_subq.c.customer_id)
        ))
    ).subquery()

    return _aggregate_customers(target_ids, limit, offset)


# ---------- 3. Overdue for reorder ----------
def _overdue_for_reorder(days_overdue: int, min_orders: int = 2,
                         limit: int = 50, offset: int = 0):
    cutoff = date.today() - timedelta(days=days_overdue)

    last_order = func.max(Invoice.invoice_date).label("last")
    order_count = func.count(distinct(Invoice.id)).label("oc")

    target_ids = (
        select(Invoice.customer_id.label("customer_id"))
        .where(Invoice.status == CLOSED_STATUS)
        .group_by(Invoice.customer_id)
        .having(and_(last_order < cutoff, order_count >= min_orders))
    ).subquery()

    return _aggregate_customers(target_ids, limit, offset)


# ---------- 4. Declining purchase behavior (YoY) ----------
def _declining_purchase_behavior(min_decline_pct: float, min_last_year_revenue: float,
                                  limit: int = 50, offset: int = 0):
    today = date.today()
    this_year_start = date(today.year, 1, 1)
    last_year_start = date(today.year - 1, 1, 1)
    last_year_end = date(today.year - 1, 12, 31)

    # Two CTEs: revenue last year, revenue this year
    last_year = (
        select(
            Invoice.customer_id.label("customer_id"),
            func.coalesce(func.sum(Invoice.total), 0).label("ly_rev"),
        )
        .where(Invoice.status == CLOSED_STATUS)
        .where(Invoice.invoice_date.between(last_year_start, last_year_end))
        .group_by(Invoice.customer_id)
        .subquery()
    )

    this_year = (
        select(
            Invoice.customer_id.label("customer_id"),
            func.coalesce(func.sum(Invoice.total), 0).label("ty_rev"),
        )
        .where(Invoice.status == CLOSED_STATUS)
        .where(Invoice.invoice_date >= this_year_start)
        .group_by(Invoice.customer_id)
        .subquery()
    )

    # Decline = (ly - ty) / ly  (when ly > 0)
    threshold = Decimal(str(min_decline_pct)) / Decimal("100")

    decline_expr = (
        (last_year.c.ly_rev - func.coalesce(this_year.c.ty_rev, 0)) / last_year.c.ly_rev
    )

    target_ids = (
        select(last_year.c.customer_id.label("customer_id"))
        .select_from(
            last_year.outerjoin(this_year, last_year.c.customer_id == this_year.c.customer_id)
        )
        .where(last_year.c.ly_rev >= min_last_year_revenue)
        .where(decline_expr >= threshold)
    ).subquery()

    return _aggregate_customers(target_ids, limit, offset)


# ---------- Shared aggregator ----------
def _aggregate_customers(target_ids_subq, limit: int, offset: int) -> dict:
    """Given a subquery of customer_ids, attach the standard aggregate columns."""
    order_count = func.count(distinct(Invoice.id)).label("order_count")
    lifetime_value = func.coalesce(func.sum(Invoice.total), 0).label("lifetime_value")
    avg_order_value = func.coalesce(func.avg(Invoice.total), 0).label("avg_order_value")
    last_order_date = func.max(Invoice.invoice_date).label("last_order_date")
    first_order_date = func.min(Invoice.invoice_date).label("first_order_date")

    base = (
        select(
            Customer.id,
            Customer.zoho_customer_id,
            Customer.name,
            Customer.email,
            Customer.phone,
            Customer.company,
            Customer.city,
            Customer.state,
            Customer.country,
            order_count,
            lifetime_value,
            avg_order_value,
            last_order_date,
            first_order_date,
        )
        .join(target_ids_subq, target_ids_subq.c.customer_id == Customer.id)
        .join(Invoice, and_(
            Invoice.customer_id == Customer.id,
            Invoice.status == CLOSED_STATUS,
        ))
        .where(Customer.email.isnot(None))
        .where(Customer.email != "")
        .group_by(
            Customer.id,
            Customer.zoho_customer_id,
            Customer.name,
            Customer.email,
            Customer.phone,
            Customer.company,
            Customer.city,
            Customer.state,
            Customer.country,
        )
        .order_by(lifetime_value.desc())
    )

    # Summary
    summary_subq = base.subquery()
    summary_stmt = select(
        func.count().label("total_count"),
        func.coalesce(func.sum(summary_subq.c.lifetime_value), 0).label("total_revenue"),
        func.coalesce(func.avg(summary_subq.c.avg_order_value), 0).label("avg_order_value"),
        func.coalesce(func.avg(summary_subq.c.order_count), 0).label("avg_orders"),
    ).select_from(summary_subq)

    summary_row = db.session.execute(summary_stmt).one()

    paged = base.limit(limit).offset(offset)
    rows = db.session.execute(paged).all()

    return {
        "rows": [row_to_dict(r) for r in rows],
        "total_count": summary_row.total_count or 0,
        "total_revenue": summary_row.total_revenue or Decimal("0"),
        "avg_order_value": summary_row.avg_order_value or Decimal("0"),
        "avg_orders": float(summary_row.avg_orders or 0),
    }


# ---------- Dispatcher ----------
def run_smart_query(key: str, params: dict, limit: int = 50, offset: int = 0) -> dict:
    """Run a smart query by key with the given params dict."""
    if key == "bought_x_last_year_not_this_year":
        return _bought_x_last_year_not_this_year(
            product_name=params.get("product_name", ""),
            limit=limit, offset=offset,
        )
    if key == "bought_x_never_bought_y":
        return _bought_x_never_bought_y(
            product_x=params.get("product_x", ""),
            product_y=params.get("product_y", ""),
            limit=limit, offset=offset,
        )
    if key == "overdue_for_reorder":
        return _overdue_for_reorder(
            days_overdue=int(params.get("days_overdue", 120)),
            min_orders=int(params.get("min_orders", 2)),
            limit=limit, offset=offset,
        )
    if key == "declining_purchase_behavior":
        return _declining_purchase_behavior(
            min_decline_pct=float(params.get("min_decline_pct", 30)),
            min_last_year_revenue=float(params.get("min_last_year_revenue", 100)),
            limit=limit, offset=offset,
        )
    raise ValueError(f"Unknown smart query: {key}")
