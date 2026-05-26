"""SQLAlchemy models matching schema.sql."""
from __future__ import annotations

from datetime import datetime, date
from decimal import Decimal
from typing import Optional

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import (
    Column, Integer, String, Text, Date, DateTime, Numeric, JSON,
    ForeignKey, Index,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

# JSONB in Postgres, JSON elsewhere — keeps SQLite usable for local tests
JsonColumn = JSON().with_variant(JSONB(), "postgresql")

db = SQLAlchemy()


class Customer(db.Model):
    __tablename__ = "customers"

    id = Column(Integer, primary_key=True)
    zoho_customer_id = Column(String(50), unique=True, nullable=False)
    name = Column(String(255))
    email = Column(String(255), index=True)
    phone = Column(String(50))
    company = Column(String(255))
    city = Column(String(100), index=True)
    state = Column(String(100))
    country = Column(String(100), index=True)
    zoho_created_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    invoices = relationship("Invoice", back_populates="customer")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "zoho_customer_id": self.zoho_customer_id,
            "name": self.name,
            "email": self.email,
            "phone": self.phone,
            "company": self.company,
            "city": self.city,
            "country": self.country,
        }


class Product(db.Model):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True)
    zoho_item_id = Column(String(50), unique=True, nullable=False)
    name = Column(String(255), index=True)
    description = Column(Text)
    rate = Column(Numeric(12, 2))
    product_type = Column(String(50))
    status = Column(String(50))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Invoice(db.Model):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True)
    zoho_invoice_id = Column(String(50), unique=True, nullable=False)
    customer_id = Column(Integer, ForeignKey("customers.id"), index=True)
    invoice_number = Column(String(50))
    invoice_date = Column(Date, index=True)
    due_date = Column(Date)
    status = Column(String(50), index=True)
    total = Column(Numeric(12, 2))
    balance = Column(Numeric(12, 2))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    customer = relationship("Customer", back_populates="invoices")
    line_items = relationship("InvoiceLineItem", back_populates="invoice",
                              cascade="all, delete-orphan")


class InvoiceLineItem(db.Model):
    __tablename__ = "invoice_line_items"

    id = Column(Integer, primary_key=True)
    zoho_line_id = Column(String(50), unique=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    product_id = Column(Integer, ForeignKey("products.id"), index=True)
    name = Column(String(255), index=True)
    quantity = Column(Numeric(12, 2))
    rate = Column(Numeric(12, 2))
    amount = Column(Numeric(12, 2))
    created_at = Column(DateTime, default=datetime.utcnow)

    invoice = relationship("Invoice", back_populates="line_items")


class SyncLog(db.Model):
    __tablename__ = "sync_log"

    id = Column(Integer, primary_key=True)
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime)
    status = Column(String(20))
    customers_synced = Column(Integer, default=0)
    products_synced = Column(Integer, default=0)
    invoices_synced = Column(Integer, default=0)
    error_message = Column(Text)


class SavedSegment(db.Model):
    __tablename__ = "saved_segments"

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    description = Column(Text)
    filter_json = Column(JsonColumn, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_run_at = Column(DateTime)


class PushHistory(db.Model):
    __tablename__ = "push_history"

    id = Column(Integer, primary_key=True)
    connector = Column(String(50))
    segment_name = Column(String(255))
    contact_count = Column(Integer)
    tag_applied = Column(String(255))
    list_id = Column(String(50))
    status = Column(String(20))
    error_message = Column(Text)
    pushed_at = Column(DateTime, default=datetime.utcnow)
