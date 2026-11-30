# Demo Script

## Deterministic local demo (no credentials)

```powershell
.\.venv\Scripts\python.exe -m backend.app.cli demo
```

Expected flow:
1. Greets user (simulated).
2. Lists flavours/prices from seed DB.
3. Answers product price question.
4. Attempts add-to-cart before registration; asks for verified name.
5. Registers name, adds items.
6. Collects delivery method and address, validates address.
7. Shows authoritative order summary with computed total.
8. Confirms only after explicit `CONFIRM <token>`.
9. Persists order and reports order number/status.
10. Duplicate confirmation returns same order (idempotent).

## HTTP mock demo

Start app, then:

```powershell
curl -X POST http://localhost:8000/api/mock/inbound -H "Content-Type: application/json" -d '{"sender":"demo","message":"hi"}'
curl -X POST http://localhost:8000/api/mock/inbound -H "Content-Type: application/json" -d '{"sender":"demo","message":"What flavours do you have?"}'
```

Responses are labelled simulated; no real WhatsApp message is sent.
