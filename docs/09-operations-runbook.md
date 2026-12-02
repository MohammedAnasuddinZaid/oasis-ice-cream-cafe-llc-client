# Operations Runbook

## Routine checks

- `GET /health/live` and `/health/ready` in monitoring.
- Watch logs for `webhook_processing_failed`, `whatsapp_outbound_failed`, `ai_fallback`, `app_error`.
- Monitor DB size/backups and webhook error rates.

## Common incidents

### Webhook verification fails
- Confirm `WHATSAPP_VERIFY_TOKEN` matches Meta config exactly.
- Confirm endpoint is reachable publicly over HTTPS.

### Webhook 401 invalid signature
- Confirm `WHATSAPP_APP_SECRET` is correct.
- Ensure proxy does not modify raw body.
- Check `WHATSAPP_REQUIRE_SIGNATURE=true` in live.

### Duplicate/out-of-order Meta events
- Expected occasionally; dedupe by `provider_message_id` prevents double-processing.
- Status events are handled separately from customer messages.

### AI provider outage
- Set `AI_PROVIDER=mock` or `AI_ENABLED=false`; deterministic booking rules continue to work (the AI only ever answered optional public questions).

### Admin locked out
- Wait for lockout window or create/reset admin via CLI/DB with secure process.

### Bad catalogue/price
- Fix in admin Products/Settings. New checkout quotes use current DB prices; stale confirmations are rejected with "review again".

## Backup/restore

- Backup PostgreSQL daily; retain per client policy.
- Before restore drill, confirm migrations and app version compatibility.
