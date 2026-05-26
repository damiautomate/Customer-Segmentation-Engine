# Customer Intelligence System

Segmentation engine for the Zoho Invoice → ActiveCampaign workflow.
Pulls customers, products, and invoices from Zoho Invoice into PostgreSQL,
exposes a premium dark UI for filtering and smart segmentation, and pushes
selected audiences to ActiveCampaign with tags and list assignments.

---

## Architecture

```
┌──────────────┐    ┌────────────┐    ┌──────────────────┐    ┌────────────────┐
│ Zoho Invoice │───▶│ sync.py    │───▶│ PostgreSQL       │───▶│ Flask app      │
│ (source)     │    │ (cron 4×d) │    │ (warehouse)      │    │ (segmentation) │
└──────────────┘    └────────────┘    └──────────────────┘    └───────┬────────┘
                                                                       │
                                                                       ▼
                                                              ┌─────────────────┐
                                                              │ ActiveCampaign  │
                                                              │ (push targets)  │
                                                              └─────────────────┘
```

---

## Local setup

### 1. PostgreSQL

```bash
createdb customer_intel
psql customer_intel -f schema.sql
```

### 2. Python environment

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Environment variables

```bash
cp .env.example .env
# Edit .env with Zoho + ActiveCampaign + DATABASE_URL
```

Zoho credentials: see **OAuth setup** below.

### 4. Run the sync

```bash
python sync.py
```

First run pulls 3 years of history (~5–30 min depending on volume).
Subsequent runs are incremental (~1 min).

### 5. Run the web app

```bash
flask --app app run --debug
# Open http://127.0.0.1:5000
```

---

## OAuth setup (Zoho Invoice)

1. **Confirm data center** — log in to Zoho Invoice; URL ends in `.com`, `.eu`, `.in`, etc. Set `ZOHO_DC` to that suffix.

2. **Create Self Client app** at <https://api-console.zoho.com>:
   - Choose **Self Client**.
   - Copy **Client ID** and **Client Secret**.

3. **Generate authorization code** (Self Client tab):
   - Scope: `ZohoInvoice.contacts.READ,ZohoInvoice.invoices.READ,ZohoInvoice.items.READ`
   - Time duration: `10 minutes`
   - Click Generate, copy the code (it expires in 10 min).

4. **Exchange for refresh token**:

   ```bash
   curl -X POST "https://accounts.zoho.{ZOHO_DC}/oauth/v2/token" \
     -d "grant_type=authorization_code" \
     -d "client_id=YOUR_CLIENT_ID" \
     -d "client_secret=YOUR_CLIENT_SECRET" \
     -d "code=THE_AUTH_CODE"
   ```

   Copy `refresh_token` from the JSON response — this is permanent.

5. **Find Organization ID** — Zoho Invoice → gear icon → Organization Profile.

Put all four values into `.env`.

---

## Project structure

```
.
├── app/
│   ├── __init__.py            # Flask app factory
│   ├── config.py              # Validated env config
│   ├── models.py              # SQLAlchemy models
│   ├── zoho/
│   │   ├── client.py          # Paginated Zoho Invoice client
│   │   └── sync.py            # Upsert logic
│   ├── connectors/
│   │   ├── base.py            # Abstract MarketingConnector
│   │   └── activecampaign.py  # Bulk Contact Importer
│   ├── segmentation/
│   │   ├── filters.py         # Manual filter query builder
│   │   └── smart_queries.py   # 4 advanced patterns
│   ├── routes/
│   │   └── segments.py        # All endpoints
│   ├── templates/             # Jinja2 + HTMX partials
│   └── static/                # CSS, JS
├── sync.py                    # Cron entry point
├── wsgi.py                    # Gunicorn entry point
├── schema.sql                 # PostgreSQL schema
├── requirements.txt
├── .env.example
├── DEPLOY.md                  # DigitalOcean deployment
└── README.md
```

---

## Features

### Manual filters (composable)
- Date range on invoice date
- Product included / excluded (substring match on line item name)
- Geography: country, state, city
- Order count: min / max
- Revenue: min / max LTV, min AOV
- Activity: active (≤90 days), lapsed (>180 days), or custom
- Sort by LTV / orders / AOV / last order / name

### Smart queries
1. **Bought X last year, not this year** — win-back targeting
2. **Bought X, never bought Y** — cross-sell candidates
3. **Overdue for reorder** — last order > N days ago, with min orders threshold
4. **Declining purchase behavior** — YoY revenue dropped by ≥ N %

### Output
- Live KPI strip: customer count, total revenue, AOV, avg orders
- Sortable results table with selection checkboxes
- Push selected customers to ActiveCampaign (tag + optional list)
- CSV export of the full segment
- Save segments to re-run later

### Connector pattern
Adding a new marketing platform (Klaviyo, HubSpot) is a 1-file change:
subclass `MarketingConnector`, implement `push_contacts`, `list_tags`,
`list_lists`, `health_check`. The UI auto-picks it up.

---

## Stack

| Layer | Tech | Why |
|---|---|---|
| Web | Flask 3 + Jinja2 + HTMX + Alpine.js | Server-rendered, no build step, single-language deploy |
| Database | PostgreSQL 14+ | JSONB for saved segments, robust aggregations |
| ORM | SQLAlchemy 2 | Type-safe query builder |
| Sync | Pure Python script (cron) | Simple, debuggable, no celery overhead |
| Styling | Hand-rolled CSS (no Tailwind build) | Editable directly post-handoff |

---

See **DEPLOY.md** for production deployment on DigitalOcean.
