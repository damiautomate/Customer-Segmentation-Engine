"""Manual filter query builder.

Accepts a FilterParams object and returns a SQLAlchemy query that yields
Customer rows augmented with aggregate columns (order_count, lifetime_value,
last_order_date, avg_order_value).

The query is purely composable: every filter is optional. The result is a
list of customer-shaped dicts ready for the UI or for ActiveCampaign push.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    and_, case, func, literal_column, select, text, distinct,
)

from ..models import db, Customer, Invoice, InvoiceLineItem


CLOSED_STATUS = "Closed"   # Adjust if client uses different status string


@dataclass
class FilterParams:
    """All optional. Empty FilterParams returns every customer with any closed invoice."""
    # Date range on invoice_date
    date_from: Optional[date] = None
    date_to: Optional[date] = None

    # Product filters
    product_name: Optional[str] = None              # 'bought X'
    product_name_excluded: Optional[str] = None     # 'never bought Y'

    # Location
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None

    # Quantitative
    min_order_count: Optional[int] = None
    max_order_count: Optional[int] = None
    min_revenue: Optional[Decimal] = None
    max_revenue: Optional[Decimal] = None
    min_avg_order_value: Optional[Decimal] = None
    min_days_since_last_order: Optional[int] = None

    # YoY comparison flag (handled by smart queries usually)
    only_active: bool = False
    only_lapsed: bool = False

    # Pagination
    limit: int = 50
    offset: int = 0
    sort_by: str = "lifetime_value"   # 'lifetime_value' | 'order_count' | 'name' | 'last_order'
    sort_dir: str = "desc"


def build_manual_filter_query(p: FilterParams):
    """Return a SQLAlchemy Select that yields rows of (Customer, agg columns).

    Use:
        stmt = build_manual_filter_query(params)
        rows = db.session.execute(stmt).all()
    """
    today = date.today()

    # Base aggregates over closed invoices
    order_count = func.count(distinct(Invoice.id)).label("order_count")
    lifetime_value = func.coalesce(func.sum(Invoice.total), 0).label("lifetime_value")
    avg_order_value = func.coalesce(func.avg(Invoice.total), 0).label("avg_order_value")
    last_order_date = func.max(Invoice.invoice_date).label("last_order_date")
    first_order_date = func.min(Invoice.invoice_date).label("first_order_date")

    invoice_join_conditions = [
        Invoice.customer_id == Customer.id,
        Invoice.status == CLOSED_STATUS,
    ]
    if p.date_from:
        invoice_join_conditions.append(Invoice.invoice_date >= p.date_from)
    if p.date_to:
        invoice_join_conditions.append(Invoice.invoice_date <= p.date_to)

    stmt = (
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
        .join(Invoice, and_(*invoice_join_conditions))
    )

    # Product inclusion filter (joins through line items)
    if p.product_name:
        stmt = stmt.join(InvoiceLineItem, InvoiceLineItem.invoice_id == Invoice.id) \
            .where(InvoiceLineItem.name.ilike(f"%{p.product_name}%"))

    # Location filters
    if p.city:
        stmt = stmt.where(Customer.city.ilike(f"%{p.city}%"))
    if p.state:
        stmt = stmt.where(Customer.state.ilike(f"%{p.state}%"))
    if p.country:
        stmt = stmt.where(Customer.country.ilike(f"%{p.country}%"))

    # Email exists (we can only push customers with emails)
    stmt = stmt.where(Customer.email.isnot(None)).where(Customer.email != "")

    stmt = stmt.group_by(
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

    # HAVING clauses (post-aggregation filters)
    # For days-since-last-order, convert to direct date comparison (portable).
    having_clauses = []
    if p.min_order_count is not None:
        having_clauses.append(order_count >= p.min_order_count)
    if p.max_order_count is not None:
        having_clauses.append(order_count <= p.max_order_count)
    if p.min_revenue is not None:
        having_clauses.append(lifetime_value >= p.min_revenue)
    if p.max_revenue is not None:
        having_clauses.append(lifetime_value <= p.max_revenue)
    if p.min_avg_order_value is not None:
        having_clauses.append(avg_order_value >= p.min_avg_order_value)
    if p.min_days_since_last_order is not None:
        cutoff = today - timedelta(days=p.min_days_since_last_order)
        having_clauses.append(last_order_date <= cutoff)
    if p.only_active:
        cutoff = today - timedelta(days=90)
        having_clauses.append(last_order_date >= cutoff)
    if p.only_lapsed:
        cutoff = today - timedelta(days=180)
        having_clauses.append(last_order_date < cutoff)

    if having_clauses:
        stmt = stmt.having(and_(*having_clauses))

    # Product exclusion: customer must have NO invoice line matching product_name_excluded
    if p.product_name_excluded:
        excluded_subq = (
            select(Invoice.customer_id)
            .join(InvoiceLineItem, InvoiceLineItem.invoice_id == Invoice.id)
            .where(InvoiceLineItem.name.ilike(f"%{p.product_name_excluded}%"))
            .where(Invoice.status == CLOSED_STATUS)
            .distinct()
            .scalar_subquery()
        )
        stmt = stmt.where(Customer.id.notin_(excluded_subq))

    # Sorting
    sort_map = {
        "lifetime_value": lifetime_value,
        "order_count": order_count,
        "name": Customer.name,
        "last_order": last_order_date,
        "avg_order_value": avg_order_value,
    }
    sort_col = sort_map.get(p.sort_by, lifetime_value)
    stmt = stmt.order_by(sort_col.desc() if p.sort_dir == "desc" else sort_col.asc())

    return stmt


def execute_with_summary(p: FilterParams) -> dict:
    """Run the filter and return paginated rows + summary metrics.

    Returns:
        {
            'rows': [row_dict, ...],
            'total_count': int,         # total matching customers
            'total_revenue': Decimal,
            'avg_order_value': Decimal,
            'avg_orders': float,
        }
    """
    base_stmt = build_manual_filter_query(p)

    # Total count and aggregates (run on the un-paginated query)
    count_subq = base_stmt.subquery()
    summary_stmt = select(
        func.count().label("total_count"),
        func.coalesce(func.sum(count_subq.c.lifetime_value), 0).label("total_revenue"),
        func.coalesce(func.avg(count_subq.c.avg_order_value), 0).label("avg_order_value"),
        func.coalesce(func.avg(count_subq.c.order_count), 0).label("avg_orders"),
    ).select_from(count_subq)

    summary_row = db.session.execute(summary_stmt).one()

    # Paginated rows
    paged_stmt = base_stmt.limit(p.limit).offset(p.offset)
    rows = db.session.execute(paged_stmt).all()

    return {
        "rows": [row_to_dict(r) for r in rows],
        "total_count": summary_row.total_count or 0,
        "total_revenue": summary_row.total_revenue or Decimal("0"),
        "avg_order_value": summary_row.avg_order_value or Decimal("0"),
        "avg_orders": float(summary_row.avg_orders or 0),
    }


def row_to_dict(row) -> dict:
    """Convert a SQLAlchemy result row to a serializable dict."""
    last_order = row.last_order_date
    days_since = (date.today() - last_order).days if last_order else 0
    return {
        "id": row.id,
        "zoho_customer_id": row.zoho_customer_id,
        "name": row.name or "",
        "email": row.email or "",
        "phone": row.phone or "",
        "company": row.company or "",
        "city": row.city or "",
        "state": row.state or "",
        "country": row.country or "",
        "order_count": int(row.order_count or 0),
        "lifetime_value": float(row.lifetime_value or 0),
        "avg_order_value": float(row.avg_order_value or 0),
        "last_order_date": last_order.isoformat() if last_order else None,
        "first_order_date": row.first_order_date.isoformat() if row.first_order_date else None,
        "days_since_last_order": days_since,
    }
