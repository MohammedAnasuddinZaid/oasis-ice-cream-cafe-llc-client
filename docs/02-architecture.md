# Architecture

## Overview

Modular monolith FastAPI app with clear boundaries:

- `backend/app/api/` — HTTP endpoints (health, webhooks, mock, admin, pages).
- `backend/app/whatsapp/` — Meta signature verification, webhook parser, provider abstraction, mock/meta adapters, outbound dispatch, processor.
- `backend/app/ai/` — provider abstraction, deterministic NLU, optional OpenAI-compatible adapter, orchestrator, tool registry.
- `backend/app/conversations/` — state machine and ordering agent that executes typed tools.
- `backend/app/catalog|cart|customers|delivery|knowledge|orders/` — deterministic business services.
- `backend/app/db/` — SQLAlchemy models/session/base.
- `backend/app/security/` — admin Argon2 auth, DB sessions, CSRF, login throttling.
- `backend/app/observability/` — structured logging/redaction.

## Data flow

1. Meta/mock webhook arrives at API boundary.
2. Raw body signature verified (live mode required).
3. Payload parsed into provider-neutral `InboundMessage` / `MessageStatus`.
4. Event persisted to `webhook_events` with unique `provider_message_id`; duplicates return accepted/no-op.
5. Customer/conversation loaded or created from verified WhatsApp identifier.
6. Inbound message stored as audit/history record.
7. AI orchestrator produces a bounded tool decision; rules fallback on failure/disabled AI.
8. Agent validates tool against conversation state and executes deterministic service code.
9. Outbound message dispatched through provider abstraction and persisted to `outbound_messages` with honest status (`SIMULATED_ACCEPTED`, `SUBMITTED`, `FAILED`).
10. Admin APIs read/update business data with auth, CSRF, validation, and audit log.

## Key invariants

- Prices/totals come from DB catalogue at checkout confirmation time.
- Orders are created only by `confirm_order` after explicit confirmation token and fresh quote fingerprint check.
- Duplicate webhook events and duplicate confirmations are idempotent.
- Secrets/tokens/PII are redacted from logs.
- Mock mode never calls Meta APIs.

## Deployment shape

- Containerized app + PostgreSQL. Run `alembic upgrade head` before serving traffic.
- Public HTTPS endpoint required for Meta webhook.
- Health endpoints: `/health/live`, `/health/ready`.
