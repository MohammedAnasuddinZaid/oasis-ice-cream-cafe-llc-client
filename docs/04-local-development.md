# Local Development

## No-credentials quickstart

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.cli seed --force
.\.venv\Scripts\python.exe -m backend.app.cli create-admin --email admin@oasis.local --password "OasisAdmin2026!" --name "Oasis Owner"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --port 8001
```

Customer chat `/chat`, admin dispatch `/admin`, driver portal `/driver`.

Or run the deterministic demo without starting the server:

```powershell
.\.venv\Scripts\python.exe -m backend.app.cli demo
```

## Simulate a WhatsApp message

```powershell
curl -X POST http://localhost:8001/api/mock/inbound `
  -H "Content-Type: application/json" `
  -d '{"sender":"demo-user","message":"Hi"}'
```

The response includes `simulated: true` and the bot reply. No Meta call is made.
Replay the whole conversation with `GET /api/mock/conversations/demo-user`.

## Quality checks

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy backend
.\.venv\Scripts\python.exe -m pytest
```

## Database migrations

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
# after model changes
.\.venv\Scripts\python.exe -m alembic revision --autogenerate -m "describe change"
```

## Reset local demo DB

Delete `data/demo.db` or `data/app.db` (development only), then rerun migrations and seed.
