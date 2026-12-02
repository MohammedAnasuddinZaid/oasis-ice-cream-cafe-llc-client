# Architecture

## Overview

Modular monolith FastAPI app with clear boundaries:

- `backend/app/api/` — HTTP endpoints (health, webhooks, mock, admin, pages).
- `backend/app/whatsapp/` — Meta signature verification, webhook parser, provider abstraction, mock/meta adapters, outbound dispatch, processor.
- `backend/app/ai/` — provider abstraction, deterministic NLU, optional OpenAI-compatible adapter, orchestrator, tool registry.
- `backend/app/bookings/` — booking i18n, deterministic NLU parsing, UAE location/serviceability, dispatch service and the conversational `BookingAgent`.
- `backend/app/catalog|customers|knowledge/` — deterministic business services (business settings, customers, FAQ/company lookup).
- `backend/app/db/` — SQLAlchemy models/session/base (including booking, driver, offer, notification and event models).
- `backend/app/security/` — admin and driver Argon2 auth, DB sessions, CSRF, login throttling.
- `backend/app/observability/` — structured logging/redaction.

## Data flow

1. Meta/mock webhook arrives at API boundary.
2. Raw body signature verified (live mode required).
3. Payload parsed into provider-neutral `InboundMessage` / `MessageStatus`.
4. Event persisted to `webhook_events` with unique `provider_message_id`; duplicates return accepted/no-op.
5. Customer/conversation loaded or created from verified WhatsApp identifier.
6. Inbound message stored as audit/history record.
7. `BookingAgent` runs the deterministic conversational flow (language, name, location, guests, date, time, review); the optional AI provider may answer a genuinely unknown public question but never changes booking state.
8. Business rules own every state change: a booking is created, the next eligible driver is offered the job, and dispatch status is persisted.
9. Outbound messages (bot replies, driver offers, customer notifications) are dispatched through the provider abstraction and persisted to `outbound_messages` with honest status (`SIMULATED_ACCEPTED`, `SUBMITTED`, `FAILED`).
10. Admin and driver APIs read/update data with auth, CSRF, validation, and an audit log.

## Key invariants

- Availability, prices and policies are never invented; unknown public questions may use the optional AI provider, but booking state is authoritative in the database.
- A booking is only reported `CONFIRMED` after a driver actually accepts; otherwise it is kept pending and flagged for human intervention.
- A driver offer, a customer notification and an acceptance are all real, auditable records.
- Duplicate webhook events and duplicate confirmations are idempotent.
- Secrets/tokens/PII are redacted from logs.
- Mock mode never calls Meta APIs.

## Deployment shape

- Containerized app + PostgreSQL. Run `alembic upgrade head` before serving traffic.
- Public HTTPS endpoint required for Meta webhook.
- Health endpoints: `/health/live`, `/health/ready`.
