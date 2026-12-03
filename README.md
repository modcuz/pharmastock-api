# PharmaStock API

**Inventory and expiry tracking for community pharmacies and small clinics.**

![CI](../../actions/workflows/ci.yml/badge.svg)

## The problem

Small pharmacies and clinics often track stock on paper or in spreadsheets. Two things go wrong again and again:

1. **Stock-outs.** A commonly used medicine runs out and nobody notices until a patient is standing at the counter.
2. **Expired stock.** Batches expire on the shelf because newer stock was dispensed first. That wastes money, and in the worst case an expired medicine reaches a patient.

Large hospital systems solve this with expensive ERP software. PharmaStock is a small, self-hostable backend that does the essential parts well.

## What it does

| Feature | How |
|---|---|
| **Batch-level inventory** | Every delivery is a batch with its own batch number, expiry date, quantity and unit cost. |
| **FEFO dispensing** | Dispensing always takes stock from the batch that expires **first** (First-Expiry-First-Out) and never from expired batches. |
| **No overselling under load** | Batch rows are locked (`SELECT … FOR UPDATE`) while dispensing, so two pharmacists dispensing at the same time can't give out stock that isn't there. A concurrency test proves it against PostgreSQL. |
| **Automatic alerts** | *Low stock* (at or below the reorder level), *expiring soon* (default 60 days) and *expired*. Alerts are deduplicated, kept up to date and closed automatically once the problem is fixed. |
| **Background scanner** | Re-checks every hour (configurable), so batches that expire overnight are flagged without anyone touching the system. |
| **Chat notifications** | New alerts can be posted to a Slack, Teams or Discord webhook. |
| **Full audit trail** | Every receive, dispense, adjustment and disposal is an append-only `StockMovement` with the user and reason. |
| **Reports** | Reorder list (out / low / ok), expiring stock with money at risk, and wastage (units and money lost to disposed stock). |
| **Role-based access** | `admin`, `pharmacist` (can change stock) and `viewer` (read-only), with JWT authentication. |

## Tech stack

Python 3.12 · FastAPI · SQLAlchemy 2.0 · PostgreSQL (SQLite for quick local runs) · Pydantic v2 · JWT (PyJWT + bcrypt) · APScheduler · pytest · Docker · GitHub Actions

## Architecture

```
app/
├── main.py            # App setup, error handling, startup/shutdown
├── config.py          # Settings from environment variables
├── database.py        # Engine and session
├── models.py          # User, Medicine, Batch, StockMovement, Alert
├── schemas.py         # Request/response models (validation)
├── security.py        # Password hashing and JWT
├── deps.py            # Auth, roles, DB session and "today" dependencies
├── scheduler.py       # Periodic alert scan
├── services/
│   ├── inventory.py   # Business rules: receive, FEFO dispense, adjust, dispose
│   └── alerts.py      # Idempotent alert engine and webhook notifier
└── routers/           # Thin HTTP layer: auth, medicines, stock, alerts, reports
```

The business rules live in `services/` and have no HTTP code in them, so they can be tested directly and reused (by the scheduler, for example). Routers only handle HTTP concerns.

### Data model

```
Medicine 1───* Batch 1───* StockMovement *───1 User
    │             │
    └──* Alert *──┘ (batch optional)
```

A batch's `quantity` is the current stock. The sum of its `StockMovement.quantity_change` always equals that quantity, which makes the history auditable.

## Getting started

### With Docker (recommended)

```bash
docker compose up --build
```

Open the interactive API docs at <http://localhost:8000/docs>.

### Without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # then set DATABASE_URL, or delete the line to use SQLite
uvicorn app.main:app --reload
```

## Walkthrough

```bash
# 1. The first account created becomes the admin
curl -X POST localhost:8000/auth/register -H 'content-type: application/json' \
  -d '{"email":"owner@example.com","full_name":"Owner","password":"password123"}'

# 2. Log in
TOKEN=$(curl -s -X POST localhost:8000/auth/token \
  -d 'username=owner@example.com&password=password123' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

# 3. Add a medicine with a reorder level
curl -X POST localhost:8000/medicines -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"name":"Amoxicillin","strength":"500 mg","form":"capsule","reorder_level":20}'

# 4. Receive a delivery
curl -X POST localhost:8000/medicines/1/batches -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"batch_number":"AMX-01","quantity":30,"expiry_date":"2027-01-10","unit_cost_cents":45}'

# 5. Dispense (FEFO picks the batch for you)
curl -X POST localhost:8000/dispense -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"medicine_id":1,"quantity":12,"reason":"Rx 1001"}'

# 6. See what needs attention
curl localhost:8000/alerts -H "Authorization: Bearer $TOKEN"
curl localhost:8000/reports/stock -H "Authorization: Bearer $TOKEN"
```

## API overview

| Method | Path | Role | Purpose |
|---|---|---|---|
| POST | `/auth/register` | first user / admin | Create a user |
| POST | `/auth/token` | — | Log in (OAuth2 password flow) |
| GET | `/auth/me` | any | Current user |
| POST | `/medicines` | staff | Add a medicine |
| GET | `/medicines?q=&low_stock_only=` | any | Search medicines with on-hand stock |
| GET / PATCH / DELETE | `/medicines/{id}` | any / staff / admin | View, edit, deactivate |
| POST | `/medicines/{id}/batches` | staff | Receive a delivery |
| GET | `/medicines/{id}/batches` | any | Batches in expiry order |
| POST | `/dispense` | staff | Dispense FEFO |
| POST | `/batches/{id}/adjust` | staff | Correct a quantity after a stock count |
| POST | `/batches/{id}/dispose` | staff | Remove an expired, recalled or damaged batch |
| GET | `/batches/{id}/movements` | any | Audit trail for a batch |
| GET | `/alerts?status=&type=` | any | Open or resolved alerts |
| POST | `/alerts/scan` | staff | Run the alert scan now |
| POST | `/alerts/{id}/resolve` | staff | Acknowledge an alert |
| GET | `/reports/stock` | any | Reorder list |
| GET | `/reports/expiring?days=` | any | Stock expiring soon, with value at risk |
| GET | `/reports/wastage?start=&end=` | any | Units and money lost to disposal |

"staff" means `admin` or `pharmacist`. Error responses are consistent JSON. For example, dispensing too much returns `409` with `{"detail": "...", "available": 10, "requested": 11}`.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./pharmastock.db` | Any SQLAlchemy URL; use PostgreSQL in production |
| `JWT_SECRET` | dev value | **Set a long random value in production** |
| `ACCESS_TOKEN_MINUTES` | `60` | Token lifetime |
| `EXPIRY_WARNING_DAYS` | `60` | How far ahead "expiring soon" looks |
| `ENABLE_SCHEDULER` | `true` | Run the background alert scan |
| `ALERT_SCAN_INTERVAL_MINUTES` | `60` | Scan frequency |
| `ALERT_WEBHOOK_URL` | empty | Slack, Teams or Discord webhook for new alerts |

## Tests

```bash
pytest                                   # fast, in-memory SQLite
DATABASE_URL=postgresql+psycopg://user:pass@localhost/pharmastock_test pytest   # also runs the concurrency test
```

The suite covers authentication and roles, FEFO allocation, skipping expired batches, all-or-nothing dispensing, adjustments, the audit trail, the alert lifecycle (open, update, resolve, reopen), reports, and concurrent dispensing on PostgreSQL. Tests use a controllable clock so they can move time forward to simulate stock expiring.

CI runs linting (ruff), the tests on SQLite **and** PostgreSQL, and a Docker build on every push and pull request.

## Design decisions

- **Batch-level, not medicine-level, stock.** Expiry belongs to a batch, so FEFO and expiry alerts aren't possible without it.
- **"Expired" means the expiry date has passed.** A batch can still be dispensed on its expiry date.
- **Soft delete for medicines.** Their history has to stay available for audits.
- **Money stored as integer cents** to avoid floating-point rounding errors.
- **Enums stored as strings**, so adding a value doesn't need a database migration.

## Roadmap

- Alembic migrations (tables are currently created on startup)
- Multiple branches or locations, with stock transfers between them
- Automatic purchase-order drafts from the reorder list
- Barcode (GS1 DataMatrix) scanning to fill in batch number and expiry
- Recall management: block and trace a batch number across all locations

## License

MIT
