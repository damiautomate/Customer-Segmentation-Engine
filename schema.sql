-- ============================================================
-- CUSTOMER INTELLIGENCE SYSTEM — POSTGRESQL SCHEMA
-- ============================================================
-- Run: psql $DATABASE_URL -f schema.sql
-- Idempotent: safe to re-run.

-- ----- Customers -----
CREATE TABLE IF NOT EXISTS customers (
    id              SERIAL PRIMARY KEY,
    zoho_customer_id VARCHAR(50) UNIQUE NOT NULL,
    name            VARCHAR(255),
    email           VARCHAR(255),
    phone           VARCHAR(50),
    company         VARCHAR(255),
    city            VARCHAR(100),
    state           VARCHAR(100),
    country         VARCHAR(100),
    zoho_created_at TIMESTAMP,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_customers_email   ON customers(email);
CREATE INDEX IF NOT EXISTS idx_customers_country ON customers(country);
CREATE INDEX IF NOT EXISTS idx_customers_city    ON customers(city);

-- ----- Products -----
CREATE TABLE IF NOT EXISTS products (
    id           SERIAL PRIMARY KEY,
    zoho_item_id VARCHAR(50) UNIQUE NOT NULL,
    name         VARCHAR(255),
    description  TEXT,
    rate         NUMERIC(12, 2),
    product_type VARCHAR(50),
    status       VARCHAR(50),
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_products_name ON products(name);

-- ----- Invoices -----
CREATE TABLE IF NOT EXISTS invoices (
    id              SERIAL PRIMARY KEY,
    zoho_invoice_id VARCHAR(50) UNIQUE NOT NULL,
    customer_id     INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    invoice_number  VARCHAR(50),
    invoice_date    DATE,
    due_date        DATE,
    status          VARCHAR(50),
    total           NUMERIC(12, 2),
    balance         NUMERIC(12, 2),
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_invoices_customer_id ON invoices(customer_id);
CREATE INDEX IF NOT EXISTS idx_invoices_invoice_date ON invoices(invoice_date);
CREATE INDEX IF NOT EXISTS idx_invoices_status      ON invoices(status);
CREATE INDEX IF NOT EXISTS idx_invoices_status_date ON invoices(status, invoice_date);

-- ----- Invoice Line Items -----
CREATE TABLE IF NOT EXISTS invoice_line_items (
    id              SERIAL PRIMARY KEY,
    zoho_line_id    VARCHAR(50) UNIQUE,
    invoice_id      INTEGER REFERENCES invoices(id) ON DELETE CASCADE,
    product_id      INTEGER REFERENCES products(id) ON DELETE SET NULL,
    name            VARCHAR(255),
    quantity        NUMERIC(12, 2),
    rate            NUMERIC(12, 2),
    amount          NUMERIC(12, 2),
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_line_items_invoice_id ON invoice_line_items(invoice_id);
CREATE INDEX IF NOT EXISTS idx_line_items_product_id ON invoice_line_items(product_id);
CREATE INDEX IF NOT EXISTS idx_line_items_name       ON invoice_line_items(name);

-- ----- Sync log -----
CREATE TABLE IF NOT EXISTS sync_log (
    id            SERIAL PRIMARY KEY,
    started_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at   TIMESTAMP,
    status        VARCHAR(20),       -- 'running', 'success', 'failed'
    customers_synced INTEGER DEFAULT 0,
    products_synced  INTEGER DEFAULT 0,
    invoices_synced  INTEGER DEFAULT 0,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_log_started_at ON sync_log(started_at DESC);

-- ----- Saved Segments (UX feature — re-runnable segments) -----
CREATE TABLE IF NOT EXISTS saved_segments (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    description TEXT,
    filter_json JSONB NOT NULL,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_run_at TIMESTAMP
);

-- ----- Push history (audit trail for ActiveCampaign pushes) -----
CREATE TABLE IF NOT EXISTS push_history (
    id             SERIAL PRIMARY KEY,
    connector      VARCHAR(50),       -- 'activecampaign', 'klaviyo', etc.
    segment_name   VARCHAR(255),
    contact_count  INTEGER,
    tag_applied    VARCHAR(255),
    list_id        VARCHAR(50),
    status         VARCHAR(20),       -- 'success', 'partial', 'failed'
    error_message  TEXT,
    pushed_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_push_history_pushed_at ON push_history(pushed_at DESC);

-- ----- updated_at trigger -----
CREATE OR REPLACE FUNCTION touch_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_customers_updated_at ON customers;
CREATE TRIGGER trg_customers_updated_at BEFORE UPDATE ON customers
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_products_updated_at ON products;
CREATE TRIGGER trg_products_updated_at BEFORE UPDATE ON products
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS trg_invoices_updated_at ON invoices;
CREATE TRIGGER trg_invoices_updated_at BEFORE UPDATE ON invoices
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
