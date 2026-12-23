# Architecture

## Overview

Worklane is a multi-tenant SaaS. Every domain object hangs off an
`Organization`; users belong to orgs through memberships that carry a role.
The web process renders server-side HTML (Jinja2) and also serves a JSON API.
Heavy or fan-out work is pushed onto a Redis-backed job queue and handled by
separate worker processes, so the web tier stays responsive.

## Services

```
                ┌──────────┐
 browser ──────▶│   web    │─────┐
                └──────────┘     ▼
                ┌──────────┐  ┌──────┐      ┌────────┐
 worker 1..n ──▶│  redis   │◀─┤queue │      │postgres│
                └──────────┘  └──────┘      └────────┘
                     ▲                        ▲
                     └──────── web ───────────┘
```

- **web** — FastAPI (uvicorn). Renders pages, serves the REST API, enqueues
  jobs.
- **worker** — consumes queues, runs jobs (email, webhook delivery, report
  generation, import processing, billing sync, SLA sweeps, digests).
- **postgres** — system of record.
- **redis** — job queues, HTTP cache, rate-limit counters, distributed locks.

## Data model (summary)

Identity: `users`, `sessions`, `email_tokens`, `api_tokens`.
Tenancy: `organizations`, `memberships`, `invites`.
Ops: `customers`, `work_orders`, `comments`, `attachments`, `items`,
`stock_movements`.
Billing: `plans`, `coupons`, `coupon_redemptions`, `invoices`,
`invoice_lines`.
Automation: `webhook_endpoints`, `webhook_deliveries`, `audit_log`,
`email_outbox`, `jobs` (mirror of queued work for the admin console).

IDs are sequential integers; org-scoped lookups are expected to filter by
`org_id` obtained from the active session.

## Job queue

Queues are Redis lists (`wl:queue:<name>`), consumed with `BLPOP` by workers.
Each queue name maps to a handler registered in `worker/jobs/`. Jobs are JSON
payloads. Delivery is at-least-once: a job is acknowledged after the handler
returns, and retries re-enqueue with a `run_after` delay.

Queues: `email`, `webhook`, `report`, `import`, `billing`, `sla`, `digest`.

## Webhooks

Orgs register endpoints with a signing secret. The `webhook` queue delivers
JSON payloads with an `X-Worklane-Signature` header, retrying with exponential
backoff up to `WEBHOOK_MAX_ATTEMPTS`. Deliveries are recorded in
`webhook_deliveries` for the org's delivery log.

## Sessions & auth

- Browser sessions: `wl_session` cookie, opaque token, hashed at rest in
  `sessions`.
- Password login with PBKDF2-SHA256 (legacy accounts also accept a migrated
  fast-hash format — see `security.py`).
- Optional TOTP two-factor.
- API tokens: `wl_` prefixed, scoped, hashed at rest.
- Signed JWTs are used for magic-link and reset flows.

## Concurrency notes

Stock movements and coupon redemptions are the sensitive write paths; both go
through service helpers that consult Redis locks where annotated. SLA sweeps
run on a schedule and may overlap with user-driven transitions.