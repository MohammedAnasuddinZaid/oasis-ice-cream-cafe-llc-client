# Business Onboarding

## Add a new business/client

1. **Create environment**: new deployment, new Postgres DB, new `.env`.
2. **Configure WhatsApp**: client-owned Meta app/WABA/phone number/token/secret; set webhook to deployment URL.
3. **Seed business data**: create a JSON seed file matching the `data/seed/oasis_ice_cream.json` schema (business, settings, service zones, FAQs, drivers). Mark fictional/demo data clearly. Run `python -m backend.app.cli seed --file ...`.
4. **Configure policies**: admin dashboard > Settings — service zones, currency and the privacy/support/cancellation/refund text.
5. **Create admin**: `python -m backend.app.cli create-admin --email owner@business.com --password 'strong-password' --name 'Owner'`.
6. **Create real drivers**: admin dashboard > Drivers (or the API). A driver with no service areas covers every zone. Replace the demo drivers before launch.
7. **Test in mock mode first**: run `python -m backend.app.cli demo` and simulate the key conversations at `/chat`.
8. **Go live**: switch `WHATSAPP_MODE=live`, verify webhook signature/challenge, send internal test messages before customer launch.

## Data safety

- Do not import fictional demo data into client production DB.
- Confirm privacy notice and data retention with the business/legal owner.
- Customer deletion endpoint redacts personal fields but keeps transactional records as required for accounting/legal purposes; review local requirements.
