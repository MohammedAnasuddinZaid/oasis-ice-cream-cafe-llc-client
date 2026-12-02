# Demo Script

## Deterministic local demo (no credentials)

```powershell
.\.venv\Scripts\python.exe -m backend.app.cli demo
```

Expected flow:
1. Greets the customer and asks which language they prefer.
2. Customer picks English; the bot keeps the warm, human tone.
3. Customer gives a name, then a location ("Al Falah, Abu Dhabi").
4. The bot confirms UAE serviceability, then collects guests, date and time window.
5. Customer reviews the summary and confirms.
6. A booking is created (`OAS-…`) and the next eligible driver is offered it.
7. The demo driver accepts; the booking becomes `CONFIRMED`.
8. Customer checks status, reschedules to another date/time, then cancels.

It uses SQLite and the mock provider; no external credentials or paid APIs.

## Three-view walkthrough (browser)

Run the app (`uvicorn ... --port 8001`) and open three tabs:

1. **Customer chat** — `http://127.0.0.1:8001/chat`
   - Send `Hi`, pick a language, and complete a booking. Use **Share my location**
     for a pin, or type an address.
2. **Admin dispatch** — `http://127.0.0.1:8001/admin`
   - Sign in, watch the booking appear in the queue, open it and dispatch it
     (assign a driver, offer availability, reschedule, complete/cancel).
3. **Driver portal** — `http://127.0.0.1:8001/driver`
   - Sign in as the offered driver (`+971500000001` / `OasisDriver2026!`), then
     **Accept** or **Can't make it**. The customer sees the confirmation or an
     honest reschedule.

## HTTP mock demo

Start the app, then:

```powershell
$body = '{"sender":"demo","message":"hi"}'
curl -X POST http://localhost:8001/api/mock/inbound -H "Content-Type: application/json" -d $body
curl -X POST http://localhost:8001/api/mock/inbound -H "Content-Type: application/json" -d '{"sender":"demo","message":"English"}'
curl "http://localhost:8001/api/mock/conversations/demo"
```

Responses are labelled `simulated: true`; no real WhatsApp message is sent. The
conversation history returns both the customer's messages and the bot's replies.

## No-driver path

To demonstrate honest handling: deactivate every driver in `/admin > Drivers`,
then book again. The bot says plainly that no driver is free yet, the booking
stays pending and appears in the admin queue flagged **Needs hands-on**. The admin
can reactivate a driver and assign them, or offer availability to the customer.
