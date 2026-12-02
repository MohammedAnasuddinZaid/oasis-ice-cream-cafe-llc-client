# Client Handover

## What is delivered

- Working FastAPI WhatsApp van-booking codebase with mock and live provider modes: customer chat, admin dispatch dashboard and driver portal on one database.
- Deterministic local demo and pytest suite (booking, dispatch, driver, webhook, admin, health).
- Alembic migrations, seed data, Docker/deployment artifacts, CI workflow.
- Admin dashboard/API, driver API, webhook handling, dedupe, signature verification, audit logging.

## What the client must provide for live WhatsApp

- Meta Business Manager/WABA access.
- WhatsApp Cloud API phone number ID and permanent access token.
- App secret and verify token.
- Public HTTPS webhook URL/domain.
- Business policies: delivery zones, pricing, hours, cancellation/refund/privacy wording.

## What remains client-specific / operational

- Production hosting, domain, TLS, backups, monitoring/alerting.
- Meta template approval and business verification where required.
- Legal/privacy review for local jurisdiction.
- Real catalogue, prices, images, stock, and staff process for handoff.

## Known MVP limitations

- No payment capture in chat.
- Synchronous webhook processing; add queue for high volume.
- Rule-based NLU in mock/default mode; LLM provider optional and bounded.
- Live Meta end-to-end not tested in this workspace because credentials were not available.
