# Admin Guide

## Access

- Open `/admin`.
- First install: set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` in env, then use bootstrap once (or create admin via CLI: `frosty create-admin ...`).
- Sessions are cookie-based with CSRF protection for state-changing requests.

## What admins can do

- **Overview**: order/conversation/handoff counts and recent orders.
- **Products**: create products, edit variant prices/availability.
- **Orders**: view orders, change status through allowed transitions only.
- **Customers**: search, correct details, redact personal data.
- **Handoff**: see pending human requests, mark handling/resolved.
- **Settings**: business profile, delivery zones/minimums, payment methods, policies.
- **FAQs**: add/delete FAQ entries used by deterministic knowledge lookup.

## Safety rules

- No hard-coded admin password; bootstrap requires env/CLI and refuses overwrite.
- All admin mutations write audit log rows.
- Order status transitions are validated server-side.
- Prices/totals shown to customers are computed from catalogue DB, not editable from chat.
