# Business Onboarding

## Add a new business/client

1. **Create environment**: new deployment, new Postgres DB, new `.env`.
2. **Configure WhatsApp**: client-owned Meta app/WABA/phone number/token/secret; set webhook to deployment URL.
3. **Seed or import catalogue**: create a JSON seed file matching `data/seed/frosty_scoops.json` schema. Mark fictional/demo data clearly. Run `frosty seed --file ...`.
4. **Configure policies**: admin dashboard > Settings — delivery zones, minimum order, pickup, payment methods, privacy/support/cancellation/refund text.
5. **Create admin**: `frosty create-admin --email owner@business.com --password 'strong-password' --name 'Owner'`.
6. **Test in mock mode first**: run `frosty demo` and simulate key conversations.
7. **Go live**: switch `WHATSAPP_MODE=live`, verify webhook signature/challenge, send internal test messages before customer launch.

## Data safety

- Do not import fictional demo data into client production DB.
- Confirm privacy notice and data retention with the business/legal owner.
- Customer deletion endpoint redacts personal fields but keeps transactional records as required for accounting/legal purposes; review local requirements.
