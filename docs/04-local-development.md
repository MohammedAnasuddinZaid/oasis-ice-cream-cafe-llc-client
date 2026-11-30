# Local Development

## No-credentials quickstart

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m backend.app.cli seed
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

Or run the deterministic demo without starting the server:

```powershell
.\.venv\Scripts\python.exe -m backend.app.cli demo
```

## Simulate a WhatsApp message

```powershell
curl -X POST http://localhost:8000/api/mock/inbound `
  -H "Content-Type: application/json" `
  -d '{"sender":"demo-user","message":"What flavours do you have?"}'
```

The response includes `simulated: true` and simulated replies. No Meta call is made.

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
