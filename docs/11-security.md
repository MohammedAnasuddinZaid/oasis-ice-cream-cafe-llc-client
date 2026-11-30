# Security Notes

## Secrets
- Secrets loaded from env/secret manager; `SecretStr` prevents accidental repr/logging.
- Never commit `.env`. `.env.example` contains placeholders only.
- Rotate WhatsApp tokens, app secret, DB credentials, and admin passwords on suspicion of leak.

## Webhook security
- Live mode requires valid `X-Hub-Signature-256` HMAC-SHA256 over raw body.
- Verification endpoint uses constant-time token comparison.
- Request size limited by `MAX_REQUEST_BYTES`.

## Data protection
- Logs redact tokens/signatures/secrets; avoid raw message bodies in logs.
- Customer profile name from WhatsApp is not treated as verified identity.
- Admin endpoints require authenticated session + CSRF for mutations.
- Passwords hashed with Argon2.

## AI safety
- AI output is untrusted: parsed as tool decision, validated against registry and state.
- Deterministic services own prices, availability, delivery, registration, confirmation, persistence.
- No prompt/tool output is executed as code.

## Production hardening still recommended
- Rate limiting/WAF at edge.
- Dedicated secrets manager and key rotation.
- External monitoring/SIEM.
- Queue-based webhook processing for scale.
- Full legal/privacy/compliance review for target market.
