"""All segmentation engine routes.

Endpoints:
    GET  /                            → Main UI shell
    POST /segments/run                → HTMX: run manual-filter segment, returns results partial
    POST /segments/smart              → HTMX: run smart query, returns results partial
    GET  /segments/export             → CSV export of last query
    POST /segments/push               → Push selected customers to ActiveCampaign
    POST /segments/save               → Save current filter as named segment
    GET  /segments/saved              → List saved segments
    POST /segments/saved/<id>/run     → Re-run a saved segment
    GET  /api/connector/tags          → JSON: AC tags
    GET  /api/connector/lists         → JSON: AC lists
    GET  /healthz                     → Health check
"""
from __future__ import annotations

import csv
import io
import json
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

from flask import (
    Blueprint, Response, current_app, flash, jsonify,
    render_template, request, redirect, url_for,
)
from sqlalchemy import select

from ..connectors import ActiveCampaignConnector, ContactPayload
from ..models import (
    db, Customer, Invoice, Product, SyncLog, SavedSegment, PushHistory,
)
from ..segmentation import (
    FilterParams, SMART_QUERIES, run_smart_query,
)
from ..segmentation.filters import execute_with_summary

logger = logging.getLogger(__name__)
bp = Blueprint("segments", __name__)


# ---------- Helpers ----------
def _parse_date(value: str) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_int(value: str) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _parse_decimal(value: str) -> Optional[Decimal]:
    if value in (None, ""):
        return None
    try:
        return Decimal(value)
    except Exception:
        return None


def _form_to_filter_params(form) -> FilterParams:
    return FilterParams(
        date_from=_parse_date(form.get("date_from", "")),
        date_to=_parse_date(form.get("date_to", "")),
        product_name=form.get("product_name") or None,
        product_name_excluded=form.get("product_name_excluded") or None,
        city=form.get("city") or None,
        state=form.get("state") or None,
        country=form.get("country") or None,
        min_order_count=_parse_int(form.get("min_order_count", "")),
        max_order_count=_parse_int(form.get("max_order_count", "")),
        min_revenue=_parse_decimal(form.get("min_revenue", "")),
        max_revenue=_parse_decimal(form.get("max_revenue", "")),
        min_avg_order_value=_parse_decimal(form.get("min_avg_order_value", "")),
        min_days_since_last_order=_parse_int(form.get("min_days_since_last_order", "")),
        only_active=form.get("status_filter") == "active",
        only_lapsed=form.get("status_filter") == "lapsed",
        limit=_parse_int(form.get("limit", "")) or 50,
        offset=_parse_int(form.get("offset", "")) or 0,
        sort_by=form.get("sort_by", "lifetime_value"),
        sort_dir=form.get("sort_dir", "desc"),
    )


def _ac_connector() -> Optional[ActiveCampaignConnector]:
    cfg = current_app.cfg  # type: ignore[attr-defined]
    if not cfg.activecampaign_ready():
        return None
    return ActiveCampaignConnector(
        api_url=cfg.ACTIVECAMPAIGN_API_URL,
        api_key=cfg.ACTIVECAMPAIGN_API_KEY,
    )


# ---------- Pages ----------
@bp.route("/")
def index():
    """Main UI shell."""
    cfg = current_app.cfg  # type: ignore[attr-defined]

    last_sync = db.session.execute(
        select(SyncLog).order_by(SyncLog.started_at.desc()).limit(1)
    ).scalar_one_or_none()

    customer_count = db.session.execute(
        select(db.func.count(Customer.id))
    ).scalar() or 0
    invoice_count = db.session.execute(
        select(db.func.count(Invoice.id))
    ).scalar() or 0

    countries = [
        r[0] for r in db.session.execute(
            select(Customer.country)
            .where(Customer.country.isnot(None))
            .where(Customer.country != "")
            .distinct()
            .order_by(Customer.country)
        ).all()
    ]

    saved = db.session.execute(
        select(SavedSegment).order_by(SavedSegment.created_at.desc()).limit(8)
    ).scalars().all()

    return render_template(
        "index.html",
        last_sync=last_sync,
        customer_count=customer_count,
        invoice_count=invoice_count,
        countries=countries,
        smart_queries=SMART_QUERIES,
        saved_segments=saved,
        ac_ready=cfg.activecampaign_ready(),
        zoho_ready=cfg.zoho_ready(),
    )


# ---------- Manual filter run ----------
@bp.route("/segments/run", methods=["POST"])
def run_segment():
    """HTMX endpoint — returns the results partial."""
    params = _form_to_filter_params(request.form)
    try:
        result = execute_with_summary(params)
    except Exception as exc:
        logger.exception("Manual filter query failed")
        return render_template("partials/error.html", message=str(exc)), 500

    # Stash filter signature in session-equivalent (return as data attrs)
    return render_template(
        "partials/results.html",
        result=result,
        params=params,
        query_kind="manual",
        query_signature=json.dumps(_filter_signature(params)),
    )


def _filter_signature(p: FilterParams) -> dict:
    """Serialize filter params for re-running (export, push)."""
    return {
        "kind": "manual",
        "date_from": p.date_from.isoformat() if p.date_from else None,
        "date_to": p.date_to.isoformat() if p.date_to else None,
        "product_name": p.product_name,
        "product_name_excluded": p.product_name_excluded,
        "city": p.city, "state": p.state, "country": p.country,
        "min_order_count": p.min_order_count, "max_order_count": p.max_order_count,
        "min_revenue": str(p.min_revenue) if p.min_revenue else None,
        "max_revenue": str(p.max_revenue) if p.max_revenue else None,
        "min_avg_order_value": str(p.min_avg_order_value) if p.min_avg_order_value else None,
        "min_days_since_last_order": p.min_days_since_last_order,
        "only_active": p.only_active, "only_lapsed": p.only_lapsed,
        "sort_by": p.sort_by, "sort_dir": p.sort_dir,
    }


# ---------- Smart query run ----------
@bp.route("/segments/smart", methods=["POST"])
def run_smart():
    key = request.form.get("smart_key", "")
    params = {k: v for k, v in request.form.items() if k != "smart_key"}
    limit = _parse_int(params.pop("limit", "50")) or 50
    offset = _parse_int(params.pop("offset", "0")) or 0

    try:
        result = run_smart_query(key, params, limit=limit, offset=offset)
    except ValueError as exc:
        return render_template("partials/error.html", message=str(exc)), 400
    except Exception as exc:
        logger.exception("Smart query failed")
        return render_template("partials/error.html", message=str(exc)), 500

    smart_meta = next((q for q in SMART_QUERIES if q["key"] == key), None)
    return render_template(
        "partials/results.html",
        result=result,
        params=None,
        query_kind="smart",
        smart_key=key,
        smart_meta=smart_meta,
        smart_params=params,
        query_signature=json.dumps({"kind": "smart", "key": key, "params": params}),
    )


# ---------- CSV Export ----------
@bp.route("/segments/export", methods=["POST"])
def export_csv():
    """Re-run the query from its signature and stream the full result set as CSV."""
    signature_raw = request.form.get("query_signature", "")
    try:
        sig = json.loads(signature_raw) if signature_raw else {}
    except json.JSONDecodeError:
        sig = {}

    rows = _run_from_signature(sig, limit=100000, offset=0)["rows"]

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Customer ID", "Name", "Email", "Phone", "Company",
        "City", "State", "Country",
        "Order Count", "Lifetime Value", "Avg Order Value",
        "First Order", "Last Order", "Days Since Last Order",
    ])
    for r in rows:
        writer.writerow([
            r["zoho_customer_id"], r["name"], r["email"], r["phone"], r["company"],
            r["city"], r["state"], r["country"],
            r["order_count"], f"{r['lifetime_value']:.2f}", f"{r['avg_order_value']:.2f}",
            r["first_order_date"] or "", r["last_order_date"] or "",
            r["days_since_last_order"],
        ])

    csv_data = output.getvalue()
    filename = f"segment_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _run_from_signature(sig: dict, limit: int, offset: int) -> dict:
    """Re-execute a query given its serialized signature."""
    if sig.get("kind") == "smart":
        return run_smart_query(sig["key"], sig.get("params", {}),
                                limit=limit, offset=offset)

    # Manual
    p = FilterParams(
        date_from=_parse_date(sig.get("date_from") or ""),
        date_to=_parse_date(sig.get("date_to") or ""),
        product_name=sig.get("product_name"),
        product_name_excluded=sig.get("product_name_excluded"),
        city=sig.get("city"), state=sig.get("state"), country=sig.get("country"),
        min_order_count=sig.get("min_order_count"),
        max_order_count=sig.get("max_order_count"),
        min_revenue=_parse_decimal(sig.get("min_revenue") or ""),
        max_revenue=_parse_decimal(sig.get("max_revenue") or ""),
        min_avg_order_value=_parse_decimal(sig.get("min_avg_order_value") or ""),
        min_days_since_last_order=sig.get("min_days_since_last_order"),
        only_active=bool(sig.get("only_active")),
        only_lapsed=bool(sig.get("only_lapsed")),
        limit=limit, offset=offset,
        sort_by=sig.get("sort_by", "lifetime_value"),
        sort_dir=sig.get("sort_dir", "desc"),
    )
    return execute_with_summary(p)


# ---------- ActiveCampaign push ----------
@bp.route("/segments/push", methods=["POST"])
def push_to_ac():
    connector = _ac_connector()
    if not connector:
        return render_template(
            "partials/error.html",
            message="ActiveCampaign credentials are not configured.",
        ), 400

    # Collect selected customer ids from form
    selected_ids = request.form.getlist("customer_ids")
    if not selected_ids:
        return render_template(
            "partials/error.html",
            message="No customers selected.",
        ), 400

    tag = request.form.get("ac_tag") or None
    list_id = request.form.get("ac_list_id") or None
    segment_label = request.form.get("segment_label", "Segment push")

    # Fetch customer rows
    rows = db.session.execute(
        select(Customer).where(Customer.id.in_([int(x) for x in selected_ids]))
    ).scalars().all()

    contacts = []
    for c in rows:
        if not c.email:
            continue
        first_name, _, last_name = (c.name or "").partition(" ")
        contacts.append(ContactPayload(
            email=c.email,
            first_name=first_name or None,
            last_name=last_name or None,
            phone=c.phone,
            company=c.company,
            city=c.city, state=c.state, country=c.country,
        ))

    result = connector.push_contacts(contacts, tag=tag, list_id=list_id)

    # Audit log
    db.session.add(PushHistory(
        connector="activecampaign",
        segment_name=segment_label,
        contact_count=result.contacts_processed,
        tag_applied=tag,
        list_id=list_id,
        status="success" if result.success else "failed",
        error_message=result.error_message,
    ))
    db.session.commit()

    return render_template("partials/push_result.html", result=result)


# ---------- Saved segments ----------
@bp.route("/segments/save", methods=["POST"])
def save_segment():
    name = (request.form.get("name") or "").strip()
    description = request.form.get("description") or ""
    signature_raw = request.form.get("query_signature", "")
    try:
        sig = json.loads(signature_raw)
    except json.JSONDecodeError:
        return jsonify({"error": "Invalid filter signature"}), 400

    if not name:
        return jsonify({"error": "Segment name is required"}), 400

    seg = SavedSegment(name=name, description=description, filter_json=sig)
    db.session.add(seg)
    db.session.commit()

    return render_template("partials/saved_item.html", segment=seg)


@bp.route("/segments/saved/<int:segment_id>/run", methods=["POST"])
def run_saved_segment(segment_id: int):
    seg = db.session.get(SavedSegment, segment_id)
    if not seg:
        return render_template("partials/error.html", message="Segment not found"), 404

    sig = seg.filter_json
    result = _run_from_signature(sig, limit=50, offset=0)
    seg.last_run_at = datetime.utcnow()
    db.session.commit()

    return render_template(
        "partials/results.html",
        result=result,
        params=None,
        query_kind="saved",
        query_signature=json.dumps(sig),
        saved_segment=seg,
    )


@bp.route("/segments/saved/<int:segment_id>/delete", methods=["DELETE"])
def delete_saved_segment(segment_id: int):
    seg = db.session.get(SavedSegment, segment_id)
    if seg:
        db.session.delete(seg)
        db.session.commit()
    return "", 200


# ---------- AC tags / lists (for the push modal) ----------
@bp.route("/api/connector/tags")
def ac_tags():
    connector = _ac_connector()
    if not connector:
        return jsonify({"error": "ActiveCampaign not configured"}), 400
    return jsonify({"tags": connector.list_tags()})


@bp.route("/api/connector/lists")
def ac_lists():
    connector = _ac_connector()
    if not connector:
        return jsonify({"error": "ActiveCampaign not configured"}), 400
    return jsonify({"lists": connector.list_lists()})


# ---------- Health ----------
@bp.route("/healthz")
def healthz():
    cfg = current_app.cfg  # type: ignore[attr-defined]
    checks: dict[str, Any] = {"db": "unknown", "zoho": "not configured",
                               "activecampaign": "not configured"}

    try:
        db.session.execute(select(1))
        checks["db"] = "ok"
    except Exception as exc:
        checks["db"] = f"error: {exc}"

    if cfg.zoho_ready():
        checks["zoho"] = "configured"
    if cfg.activecampaign_ready():
        connector = _ac_connector()
        ok, msg = connector.health_check() if connector else (False, "no connector")
        checks["activecampaign"] = "ok" if ok else f"error: {msg}"

    return jsonify(checks)
