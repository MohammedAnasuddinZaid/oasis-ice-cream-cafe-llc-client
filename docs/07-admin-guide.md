# Admin Guide

## Access

- Open `/admin`.
- First install: set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` in env, then use bootstrap once (or create an admin via CLI: `python -m backend.app.cli create-admin ...`).
- Sessions are cookie-based with CSRF protection for state-changing requests. The admin CSRF cookie is `frosty_csrf` and the header is `X-CSRF-Token`.

## What admins can do

- **Dispatch**: live booking queue with status, area, guests and date/time; assign a driver (confirm), send an availability offer to the customer, reschedule, complete or cancel.
- **Drivers**: add drivers (name, phone, password, vehicle, service areas) and activate/deactivate them; a driver with no areas covers every zone.
- **Booking detail**: offers, timeline of events and the full message log (simulated in mock mode, real in live mode).
- **Conversations**: view customer conversations and hand off to a human if the AI cannot help.
- **Settings**: business profile, service zones, currency and policies.
- **FAQs**: add/delete FAQ entries used by deterministic knowledge lookup.

## Driver portal

- `/driver` — drivers sign in with their phone and password and see new job offers with **Accept** / **Can't make it**, plus confirmed jobs and history. Driver CSRF cookie is `oasis_driver_csrf`.

## Safety rules

- No hard-coded admin password; bootstrap requires env/CLI and refuses overwrite.
- All admin mutations write audit log rows.
- Booking status transitions are validated server-side; the customer is only told a booking is confirmed after a driver actually accepts.
- Prices, availability and policies are never invented in chat; the Oasis team shares a quote directly.
