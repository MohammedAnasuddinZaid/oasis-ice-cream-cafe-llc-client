# Assumptions and Scope

## Chosen defaults

- **Stack**: Python 3.11+, FastAPI, SQLAlchemy 2.x, Alembic, Pydantic, pytest, Ruff, mypy.
- **Development/test database**: SQLite file (`sqlite:///./data/app.db`). Production: PostgreSQL via `DATABASE_URL`.
- **Meta WhatsApp**: Cloud API only, Graph API version configurable (`WHATSAPP_GRAPH_API_VERSION`, default `v27.0`).
- **AI provider**: deterministic offline rules by default (`AI_PROVIDER=mock`). Optional OpenAI-compatible provider can be enabled by config; AI never controls money, registration validation, confirmation, or persistence.
- **Admin UI**: lightweight server-rendered HTML dashboard at `/admin` + JSON admin API under `/api/admin/*`. No Node build step.
- **Payments**: no in-chat payment capture in MVP. Orders are confirmed with `payment_status=PENDING` and a configured payment method label (cash/UPI on delivery/pickup) for the store to collect.
- **Seed data**: explicitly fictional "Frosty Scoops" catalogue and policies in `data/seed/frosty_scoops.json`.

## Explicitly mocked or simulated

- **WhatsApp delivery in mock mode**: `POST /api/mock/inbound` and mock provider create `OutboundMessage` rows with `simulated=true` and `SIMULATED_ACCEPTED`. No real WhatsApp message is sent.
- **AI in mock mode**: `OfflineProvider` uses deterministic rules; it is not an LLM.
- **Live Meta credentials**: not present in repo; live flow is implemented but not end-to-end tested against Meta.

## Scope boundaries

- Single business/location by default; schema includes `business_id` for future multi-tenant work.
- No payment gateway, no delivery partner integration, no background worker/queue in MVP. Webhook processing is synchronous after durable acceptance; queue is the documented upgrade path.
- No automatic customer identity from WhatsApp profile name; verified name is collected in-chat.
- Admin dashboard is functional MVP, not a polished design system.

## Known limitations

- SQLite is for dev/tests; PostgreSQL should be used for production concurrency.
- Rule-based NLU handles common ordering phrases; unusual phrasing may fall back to clarification/help.
- Webhook POST returns after processing in MVP; Meta retries can still occur on timeouts at higher volume—idempotency/dedup protects correctness.
- Real WhatsApp media/template business-verification flows are not fully exercised without live credentials.
