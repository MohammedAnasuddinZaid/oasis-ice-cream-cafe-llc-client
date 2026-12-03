# Oasis Ice Cream Cafe — WhatsApp Van Booking

A warm, conversational WhatsApp booking assistant for **Oasis Ice Cream Cafe LLC** (UAE). Customers book the ice-cream van for an event — a headcount, a date, a time window and an address. No flavours, no cart, no checkout form. One shared database powers three connected views: the **customer chat**, the **admin dispatch dashboard**, and the **driver portal**.

Built on the official **Meta WhatsApp Cloud API**, with a deterministic **mock/local mode** that runs with no Meta credentials, no paid LLM key and no paid database.

> **Fictional demo data only.** The seeded business, zones, driver names/phones and policies are for local testing and must be replaced before a live launch.

## What is implemented

- **Warm, multilingual conversation**
  - Greeting → language picker, then a human, unhurried flow: name → location → confirmation → guests → date → time → review → submit.
  - Seven customer languages besides English: العربية, اردو, हिंदी, മലയാളം, தமிழ், বাংলা, Tagalog. The choice is persisted, restorable and changeable at any time without losing the draft.
  - Location accepted three ways: a native WhatsApp **pin**, a **Google Maps link**, or a typed **address** (villa/house number + area). Honest UAE serviceability — a legacy Hyderabad pin is correctly flagged as out of area.
  - Natural changes, reschedules and cancellations in plain words — no commands like `R`.
- **Deterministic dispatch (business logic is authoritative)**
  - Booking → visible in admin → next eligible driver offered the job → **Accept** or **Reject**.
  - On accept the customer gets a sweet confirmation; on reject the next driver is tried, and if none can take it the booking is kept pending and flagged for **human intervention** with an honest reschedule offer.
  - Availability, prices and booking state are never invented. Unknown public questions may use an optional OpenAI-compatible provider; business facts never do.
- **Three connected views, one database**
  - Customer chat at `/chat` (simulated WhatsApp, labelled honestly).
  - Admin dispatch dashboard at `/admin`: live booking queue, driver assignment, availability offers, reschedule, complete/cancel, driver management, timeline and message log, Customer 360 (profile, bookings, conversations, consent), plus the Phase 2 Operations tab.
  - Driver portal at `/driver`: mobile-friendly sign-in, new job offers with Accept / Can't make it, confirmed jobs, history, a self-service availability toggle, and a completion report with optional voice input.
- **Phase 2 operations**
  - **Dispatch control tower** (`/admin` → Operations): a per-job table with an explicit next required action, plus counters for unassigned, awaiting driver/customer, upcoming, missing reports and driver availability.
  - **Driver availability** — declared availability (`AVAILABLE`/`BUSY`/`UNAVAILABLE`/`OFF_SHIFT`/`SUSPENDED`) is stored separately from the account being active and from last-known location, with an append-only history. A driver cannot silently abandon a confirmed job.
  - **Service-completion reports** — a driver records what was actually served (validated quantity + unit), which completes the booking; reports can be corrected with a reason and every previous version is preserved. Admins review reports. Voice input is transcribed (mock offline, or an OpenAI-compatible provider when configured) and only *proposes* fields — the driver confirms before anything is saved.
  - **Analytics** — driver performance (offers/accepted/rejected/expired, response rate, average response time, completion and report rates with small-sample flags), zone demand and coverage, and consumption totals that never add across different units. CSV export for drivers/reports/consumption.
- **Engineering**
  - FastAPI, SQLAlchemy 2.x, Alembic, Pydantic settings, pytest, Ruff, mypy, Hypothesis (dev-only property tests).
  - Argon2 admin and driver auth, DB-backed sessions, CSRF on mutations, login throttling, audit log.
  - SQLite for local dev/tests; PostgreSQL-ready via `DATABASE_URL`. Docker, docker-compose and a Hostinger VPS guide included.

## Correct startup (Windows / PowerShell)

This is a **Python/FastAPI** project. There is **no `package.json`, no Node.js frontend and no npm build**.

### Prerequisites
- Python 3.11+ (3.12 recommended). Verified here with Python 3.14 in `.venv`.
- Git.

### Install, migrate, seed and run (no credentials required)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.cli seed --force
.\.venv\Scripts\python.exe -m backend.app.cli create-admin --email admin@oasis.local --password "OasisAdmin2026!" --name "Oasis Owner"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8001
```

### Local URLs
- Customer chat: `http://127.0.0.1:8001/chat`
- Admin dispatch dashboard: `http://127.0.0.1:8001/admin`
- Driver portal: `http://127.0.0.1:8001/driver`
- Health: `/health`, liveness `/health/live`, readiness `/health/ready`
- OpenAPI docs: `http://127.0.0.1:8001/docs`

Local admin login: `admin@oasis.local` / `OasisAdmin2026!` (change before any real use).

### Seeded demo drivers
| Name | Phone | Password | Covers |
|---|---|---|---|
| Rashid | `+971500000001` | `OasisDriver2026!` | every zone |
| Imran | `+971500000002` | `OasisDriver2026!` | Abu Dhabi zones |
| Suresh | `+971500000003` | `OasisDriver2026!` | Dubai / Sharjah / Ajman |

### Deterministic demo (no browser)

```powershell
.\.venv\Scripts\python.exe -m backend.app.cli demo
```

Drives the whole journey in the terminal: greeting, language, name, location, guests, date, a driver accepting, a status check, a reschedule and a cancel. Uses SQLite and the mock provider; no external credentials.

### Simulate a WhatsApp message over HTTP

```powershell
curl -X POST http://localhost:8001/api/mock/inbound `
  -H "Content-Type: application/json" `
  -d '{"sender":"demo-user","message":"Hi"}'
```

Use `GET /api/mock/conversations/{sender}` to replay the full conversation (inbound and bot replies). Responses are labelled `simulated: true`; no real message is sent.

## Quality checks

```powershell
.\.venv\Scripts\python.exe -m ruff check backend
.\.venv\Scripts\python.exe -m mypy backend
.\.venv\Scripts\python.exe -m pytest backend/tests -q
.\.venv\Scripts\python.exe -m backend.app.cli check-config
```

### Conversation simulation harness

The reusable harness runs every scenario against an isolated SQLite database and
the real mock-WhatsApp endpoint, then asserts both the visible reply and the
stored customer/booking/dispatch state. It covers the supplied transcript
regressions, corrections, social messages, resends, duplicate submissions,
unrelated and ambiguous messages, date/time/location edges, driver rejection
reasons, state transitions, parallel customers, provider failures, auth isolation
and UI history persistence.

```powershell
# Full run (longer than the unit suite). JSON results + readable summary land in
# D:\oasis-qa\simulations (or a temp directory when D: is unavailable).
.\.venv\Scripts\python.exe -m backend.qa.simulation

# One scenario, or every scenario with a tag.
.\.venv\Scripts\python.exe -m backend.qa.simulation --only transcript_thank_you_keeps_booking
.\.venv\Scripts\python.exe -m backend.qa.simulation --tag core --tag fast

# List scenarios or replay with a fixed seed.
.\.venv\Scripts\python.exe -m backend.qa.simulation --list
.\.venv\Scripts\python.exe -m backend.qa.simulation --seed 42
```

Artifacts: `results.json` (checks + transcript per scenario), `summary.txt`
(readable pass/fail summary), and `failure-<scenario>.json` for any failure with a
replay command. The normal pytest gate also runs the `fast` subset via
`backend/tests/test_simulation_harness.py`.

## Configuration

See [.env.example](.env.example). Important rules:

- `WHATSAPP_MODE=mock` is the default. Live mode requires `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, and keeps signature verification enabled.
- `AI_PROVIDER=mock` is the default. Live AI providers are optional and bounded; failures fall back to deterministic rules.
- `TRANSCRIPTION_PROVIDER=mock` is the default (offline; the mock returns an operator-supplied hint only). Set `TRANSCRIPTION_PROVIDER=openai_compatible` with `TRANSCRIPTION_API_KEY` to use a real speech-to-text service; when unconfigured the endpoint answers honestly with 503 instead of inventing a transcript.
- `AUTO_CREATE_SCHEMA=false` by default. Use `alembic upgrade head`; set `AUTO_CREATE_SCHEMA=true` only for quick local/dev bootstrap.
- Production should set `APP_ENV=production`, a strong `SECRET_KEY`, explicit `CORS_ORIGINS`, PostgreSQL `DATABASE_URL`, and run behind HTTPS.

## Admin and driver auth

- Admin: `POST /api/admin/login` (session cookie + `X-CSRF-Token`). Bootstrap once with `ADMIN_BOOTSTRAP_EMAIL`/`ADMIN_BOOTSTRAP_PASSWORD`, or create with `backend.app.cli create-admin`.
- Driver: `POST /api/driver/login` with the driver's phone and password (cookies `oasis_driver` + `oasis_driver_csrf`).

## Project layout

```text
backend/app/
  ai/             # AI provider abstraction, bounded fallback, transcription
  api/            # health, webhook, mock, admin API, driver API, pages/templates
  bookings/       # i18n, parsing, location, dispatch/ops service, booking agent
  catalog/        # business settings
  conversations/  # conversation state and messages
  customers/      # customer identity/consent
  db/             # SQLAlchemy base/session/models (booking, ops, platform)
  knowledge/      # FAQ/company lookup and gap capture
  observability/  # structured logging/redaction
  security/       # admin auth, driver auth, sessions, CSRF
  whatsapp/       # webhook parser, signature, providers, dispatch
backend/migrations/  # Alembic
backend/tests/       # pytest suite (booking, dispatch, driver, webhook, admin, health)
backend/qa/          # reusable conversation simulation harness
data/seed/           # Oasis seed data (zones, FAQs, drivers)
docs/                # assumptions, architecture, setup, ops, Hostinger guide, handover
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
- [docs/12-hostinger-vps-docker.md](docs/12-hostinger-vps-docker.md) — Hostinger VPS + Docker deployment
- [docs/13-qa-tooling.md](docs/13-qa-tooling.md) — Hypothesis / Promptfoo evaluation and decision
- [docs/14-phase2-operations.md](docs/14-phase2-operations.md) — availability, completion reports, voice and analytics

## Verification status (honest)

| Area | Status | Notes |
|---|---|---|
| Ruff lint | Passed locally | `.\.venv\Scripts\python.exe -m ruff check backend` |
| Mypy type check | Passed locally | `.\.venv\Scripts\python.exe -m mypy backend` |
| Pytest suite | Passed locally | 100 tests: booking flow, 8-language parsing and mid-chat language changes, UAE serviceability, dispatch, driver accept/reject, availability, service reports and corrections, voice parsing, analytics, Customer 360, admin/driver API isolation, webhook verification/signature, health, transcript regressions, Hypothesis parser properties. |
| Conversation simulations | 24/24 passed | `python -m backend.qa.simulation` - isolated DB per scenario, real state assertions, JSON + summary artifacts. |
| Alembic migration | Applied locally | SQLite DB upgraded to `e7a8b9c0d1e2` (head); `alembic check` reports no pending model changes. |
| Local demo | Passed locally | `python -m backend.app.cli demo` runs the full booking journey |
| Mock HTTP end-to-end | Verified locally | Chat → booking → admin queue → driver accept → customer confirmation → admin complete |
| Live Meta WhatsApp end-to-end | **Not tested** | No client Meta credentials in this workspace; live path exists and must be validated with a real WABA/phone/token/app secret/webhook |
| Paid LLM provider end-to-end | **Not tested** | Deterministic path tested; the OpenAI-compatible adapter is config-gated and untested against a live paid key here |
| PostgreSQL / VPS deployment | **Not deployed** | Docs and Docker provided; deployment requires client infrastructure and credentials |

## Known limitations / MVP boundaries

- Webhook processing is synchronous in the MVP; idempotency protects correctness, but a queue/worker is recommended for higher volume.
- Deterministic NLU covers common booking phrasing; unusual wording may need a clarification. AI is optional and bounded.
- The admin and driver UIs are functional MVPs, not a full design system.
- Live WhatsApp, template approval, business verification, rate limits and production operations require client Meta/business setup.
- No deposit/payment capture in chat; the Oasis team shares a quote and confirms terms directly.

## Security notes

- Never commit `.env` or secrets. Use `.env.example` as a template.
- Live mode enforces webhook signature verification.
- Admin and driver passwords are Argon2-hashed; sessions are DB-backed; mutating requests require CSRF.
- Logs redact secrets/tokens and avoid raw sensitive payloads.
- AI output is untrusted and validated through typed tools; no prompt is executed as code.
