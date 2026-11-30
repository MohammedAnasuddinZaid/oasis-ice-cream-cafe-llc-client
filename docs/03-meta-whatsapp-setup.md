# Meta WhatsApp Cloud API Setup

## Prerequisites

- Meta Business account and WhatsApp Business Account (WABA).
- A WhatsApp phone number in Cloud API.
- Public HTTPS URL for your webhook (ngrok for dev, real domain in prod).
- App secret, verify token, permanent/system-user access token, phone number ID.

## Configure

1. Copy `.env.example` to `.env`.
2. Set:
   - `WHATSAPP_MODE=live`
   - `WHATSAPP_ACCESS_TOKEN=<token>`
   - `WHATSAPP_PHONE_NUMBER_ID=<phone_number_id>`
   - `WHATSAPP_BUSINESS_ACCOUNT_ID=<waba_id>`
   - `WHATSAPP_APP_SECRET=<app_secret>`
   - `WHATSAPP_VERIFY_TOKEN=<random verify token>`
   - `WHATSAPP_GRAPH_API_VERSION=v27.0` (or current supported)
   - `PUBLIC_WEBHOOK_URL=https://your-domain`
3. Start app and ensure `GET /health/ready` returns database ok.
4. In Meta App Dashboard > WhatsApp > Configuration, set callback URL to `https://your-domain/webhooks/whatsapp` and verify token to the same value.
5. Subscribe to webhook fields including messages and message status updates.
6. Send a test message from an allowed number.

## Verification and signature

- GET verification: Meta calls with `hub.mode=subscribe`, `hub.verify_token`, `hub.challenge`. App returns the integer challenge only when token matches.
- POST signature: App verifies `X-Hub-Signature-256` as HMAC-SHA256 of the exact raw request body using `WHATSAPP_APP_SECRET`. Invalid/missing signature returns 401 and event is not processed.
- Never disable signature verification in production.

## Live-mode caveats

- Phone number quality/rate limits, template approvals, and business verification are outside app code.
- Template messages may be required outside the customer service window; this MVP sends session text/interactive replies.
- Test with Meta test numbers/sandbox before using customer-facing numbers.
- Do not claim live WhatsApp was tested unless you ran it with real credentials.
