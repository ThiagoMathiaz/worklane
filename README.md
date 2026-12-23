# Worklane

Worklane is a field-service operations platform. Teams use it to dispatch work
orders, manage customers and inventory, bill clients, and automate handoffs
with webhooks.

## Features

- **Organizations & roles** — invite teammates, assign owner / admin / agent /
  member roles, per-org seat limits.
- **Work orders** — dispatch, assignment, SLA tracking, comments, attachments,
  a full status lifecycle.
- **Customers & inventory** — contact records, stock items with movement
  history, reserved quantities.
- **Billing** — plans, coupons, prorated invoices, account credit.
- **Automation** — webhooks with signed deliveries and retries, scheduled
  SLA checks, nightly digests.
- **API** — token-scoped REST API for integrations.

## Stack

| Component   | Tech                                      |
|-------------|-------------------------------------------|
| Web app     | Python 3.12, FastAPI, Jinja2              |
| Database    | PostgreSQL 16                             |
| Broker      | Redis 7 (job queue, cache, rate limiting) |
| Workers     | Dedicated consumer processes              |
| Packaging   | Docker Compose                            |

## Running

```bash
cp .env.example .env
docker compose up --build
```

The app listens on `http://localhost:8080` by default (change `WEB_PORT`).
On first boot the database is initialized and seeded with a demo organization
(`seed.py` is idempotent).

## Layout

```
app/            web application (routers, services, templates)
worker/         background job consumers
scripts/        seed + maintenance utilities
docs/           architecture notes
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design overview.