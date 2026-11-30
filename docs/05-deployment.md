# Deployment

## Environment

- Set `APP_ENV=production`, strong `SECRET_KEY`, explicit `CORS_ORIGINS`.
- Set `AUTO_CREATE_SCHEMA=false`; use Alembic migrations.
- Use PostgreSQL `DATABASE_URL`.
- Configure WhatsApp live credentials and verify webhook signature is enabled.
- Run behind HTTPS reverse proxy; set trusted proxy headers at the proxy layer.

## Docker

```bash
cp .env.example .env
# edit .env for production values
docker compose up --build -d
docker compose logs -f app
```

The container command runs `alembic upgrade head` before starting Uvicorn.

## Health and operations

- Liveness: `GET /health/live`
- Readiness: `GET /health/ready` (checks DB)
- Logs are structured JSON to stdout/stderr; ship to your log platform.
- Back up PostgreSQL regularly; test restore.

## Security checklist

- Rotate Meta tokens/secrets if leaked.
- Do not expose `/docs` publicly in hardened production unless intentionally needed.
- Admin bootstrap endpoint refuses once an admin exists; create/reset admins through CLI/DB process.
- Use strong admin passwords; Argon2 hashes are stored.
- Review audit log for admin actions.
