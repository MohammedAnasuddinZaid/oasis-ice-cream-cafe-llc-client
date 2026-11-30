# Frosty Scoops WhatsApp Ordering Agent

Production-oriented WhatsApp ice cream ordering agent built with the official **Meta WhatsApp Cloud API**. The repo includes a deterministic **mock/local mode** that runs with no Meta credentials, no paid LLM key, and no paid database.

> **Fictional demo data only.** The seeded business, catalogue, prices, policies, and addresses are for local testing and must be replaced before any real client onboarding.

## What is implemented

- **WhatsApp integration boundary**
  - Official Meta Cloud API webhook verification (`GET /webhooks/whatsapp`) and signature verification (`POST /webhooks/whatsapp`, HMAC-SHA256 over raw body).
  - Provider-neutral inbound/status parsing, durable webhook deduplication (`webhook_events.provider_message_id` unique), status-event separation, safe 200-ack after durable acceptance.
  - Mock provider and mock inbound API (`POST /api/mock/inbound`) with honest `simulated=true` / `SIMULATED_ACCEPTED` records.
- **Conversational ordering**
  - Persistent conversation state machine, cart, catalogue lookup, FAQ/knowledge answers, delivery/pickup collection, address validation, checkout summary, explicit confirmation token, idempotent order creation.
  - Registration gate: WhatsApp profile name is not treated as verified identity; name is collected in chat before order-dependent actions.
  - AI provider abstraction with deterministic offline rules default; optional OpenAI-compatible provider. AI decisions are bounded to typed tools; prices/totals/confirmation/persistence remain deterministic backend code.
- **Admin**
  - Authenticated admin JSON API (`/api/admin/*`) with Argon2 passwords, DB-backed sessions, CSRF for mutating requests, login throttling, audit log.
  - Server-rendered authoring dashboard at `/admin` with product/variant/image management, prompt-assisted drafts, FAQ/knowledge/buzzword editing, settings, knowledge-gap resolution, and diagnostics.
- **Dynamic shop knowledge (CAG/RAG)**
  - Local hybrid retrieval over products, FAQs, policies, and knowledge articles with phonetic/fuzzy normalization for typos and buzzwords.
  - Versioned in-process shop snapshot cache with DB-backed invalidation, TTL, and bounded size.
  - Admin edits bump `knowledge_version` and invalidate cache; chat reflects changes automatically.
- **Conversation intelligence**
  - Handles severe misspellings, buzzwords, quantity/size disambiguation, cart-item matching, address corrections, handoff cancellation, ordering pause, reorder-last-order, saved addresses, popular products, and knowledge-gap capture.
- **Engineering**
  - FastAPI, SQLAlchemy 2.x, Alembic, Pydantic settings, pytest, Ruff, mypy.
  - SQLite for local dev/tests; PostgreSQL-ready via `DATABASE_URL`.
  - Seed data, CLI, Dockerfile, docker-compose, GitHub Actions CI, docs.

## Correct startup (Windows / PowerShell)

This is a **Python/FastAPI** project. There is **no `package.json`, no Node.js frontend, and no npm build**. Commands like `npm run dev` / `npm run build` fail at repo root because npm is not used here; use the Python commands below.

### Prerequisites
- Python 3.11+ (3.12 recommended). The repo was verified with Python 3.14 in `.venv`.
- Git.

### Install and run (no credentials required)

```powershell
# from repo root
py -3.12 -m venv .venv                # or use an existing compatible Python
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env           # mock mode defaults; no secrets needed
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.cli seed
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

### Local URLs
- API: `http://127.0.0.1:8000/`
- Health (liveness alias): `http://127.0.0.1:8000/health`
- Liveness: `http://127.0.0.1:8000/health/live`
- Readiness (DB check, returns 503 if unavailable): `http://127.0.0.1:8000/health/ready`
- OpenAPI docs: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- Admin dashboard: `http://127.0.0.1:8000/admin`

## Quickstart (no credentials)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
# For local dev you can set AUTO_CREATE_SCHEMA=true, or run migrations:
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.cli seed
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

### Deterministic demo

```powershell
.\.venv\Scripts\python.exe -m backend.app.cli demo
```

The demo runs the full local journey: browse flavours, price lookup, registration gate, add to cart, delivery address validation, checkout summary, explicit `CONFIRM <token>`, persisted order, idempotent replay, order status query. It uses SQLite and the mock provider; no external credentials or paid APIs.

### Simulate a WhatsApp message over HTTP

```powershell
curl -X POST http://localhost:8000/api/mock/inbound `
  -H "Content-Type: application/json" `
  -d '{"sender":"demo-user","message":"What flavours do you have?"}'
```

Response includes simulated replies and `simulated: true`. No real WhatsApp message is sent.

## Quality checks

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy backend
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m backend.app.cli check-config
```

## Configuration

See [.env.example](.env.example). Important rules:

- `WHATSAPP_MODE=mock` is the default. Live mode requires `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, and keeps signature verification enabled.
- `AI_PROVIDER=mock` is the default. Live AI providers are optional; failures fall back to deterministic rules.
- `AUTO_CREATE_SCHEMA=false` by default. Use `alembic upgrade head` for schema management; set `AUTO_CREATE_SCHEMA=true` only for quick local/dev bootstrap.
- Production should set `APP_ENV=production`, strong `SECRET_KEY`, explicit `CORS_ORIGINS`, PostgreSQL `DATABASE_URL`, and run behind HTTPS.

## Admin

- Dashboard: `GET /admin`
- Bootstrap (one-time, env-gated): set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD`, then `POST /api/admin/bootstrap`.
- CLI: `.\.venv\Scripts\python.exe -m backend.app.cli create-admin --email ... --password ... --name ...`

Admin mutating endpoints require an authenticated session cookie and `X-CSRF-Token`.

## Project layout

```text
backend/app/
  ai/             # AI provider abstraction, NLU fallback, orchestrator, prompts
  api/            # health, webhook, mock inbound, admin API
  cart/           # cart service
  catalog/        # products, business settings
  conversations/  # state machine, ordering agent
  customers/      # customer identity/consent/registration
  db/             # SQLAlchemy base/session/models
  delivery/       # zones, address validation, quotes
  knowledge/      # FAQ/company info lookup
  observability/  # structured logging/redaction
  orders/         # checkout, confirmation, idempotency, status
  security/       # admin auth, sessions, CSRF
  whatsapp/       # webhook parser, signature, providers, dispatch
backend/migrations/  # Alembic
backend/tests/       # pytest suite
data/seed/           # fictional seed data
docs/                # assumptions, architecture, setup, ops, handover
```

## Documentation

- [docs/01-assumptions.md](docs/01-assumptions.md)
- [docs/02-architecture.md](docs/02-architecture.md)
- [docs/03-meta-whatsapp-setup.md](docs/03-meta-whatsapp-setup.md)
- [docs/04-local-development.md](docs/04-local-development.md)
- [docs/05-deployment.md](docs/05-deployment.md)
- [docs/06-business-onboarding.md](docs/06-business-onboarding.md)
- [docs/07-admin-guide.md](docs/07-admin-guide.md)
- [docs/08-client-handover.md](docs/08-client-handover.md)
- [docs/09-operations-runbook.md](docs/09-operations-runbook.md)
- [docs/10-demo-script.md](docs/10-demo-script.md)
- [docs/11-security.md](docs/11-security.md)

## Verification status (honest)

| Area | Status | Notes |
|---|---|---|
| Ruff lint | Passed locally | `.\.venv\Scripts\python.exe -m ruff check .` |
| Mypy type check | Passed locally | `.\.venv\Scripts\python.exe -m mypy backend` |
| Pytest suite | Passed locally | Includes webhook verification/signature, mock inbound, catalog, delivery, cart, orders idempotency, conversation flow, admin bootstrap/login/CSRF/product update, and health endpoints. |
| Alembic migration | Generated and applied locally | Initial revision `0a6a1ff5bf1d`; `alembic upgrade head` on SQLite |
| Local demo | Passed locally | `python -m backend.app.cli demo` completed full order flow with persisted/idempotent order |
| Mock HTTP inbound | Covered by tests/demo | No real WhatsApp API calls |
| Live Meta WhatsApp end-to-end | **Not tested** | No client Meta credentials available in this workspace; live code path exists but must be validated with real WABA/phone/token/app secret/webhook |
| Paid LLM provider end-to-end | **Not tested** | Default/mock deterministic path tested; OpenAI-compatible adapter is config-gated and untested against a live paid key here |
| PostgreSQL production deployment | **Not tested end-to-end** | SQLAlchemy/Alembic/Postgres config and docker-compose provided; no live Postgres deployment executed in this workspace |
| Production deployment | **Not deployed** | Repository contains Docker/CI/docs; actual deployment requires client infrastructure and credentials |

## Known limitations / MVP boundaries

- No in-chat payment capture; orders are confirmed with pending payment method label.
- Webhook processing is synchronous in MVP; idempotency protects correctness, but a queue/worker is recommended for higher volume.
- Deterministic NLU covers common ordering intents; unusual phrasing may require clarification. AI is optional and bounded.
- Admin UI is functional and authoring-oriented, but still a server-rendered MVP rather than a polished design system.
- Live WhatsApp, template approval, business verification, rate limits, and production operations require client Meta/business setup.

## Security notes

- Never commit `.env` or secrets. Use `.env.example` as template.
- Live mode enforces webhook signature verification.
- Admin passwords are Argon2-hashed; sessions are DB-backed; mutating requests require CSRF.
- Logs redact secrets/tokens and avoid raw sensitive payloads.
- AI output is untrusted and validated through typed tools; no prompt is executed as code.
