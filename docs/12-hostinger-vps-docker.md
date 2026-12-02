# Hostinger VPS + Docker Deployment

This guide deploys the Oasis booking app to a **Hostinger VPS** using Docker and
docker-compose, behind HTTPS. It is written for a clean Ubuntu 22.04/24.04 VPS.

> Do **not** run any step that purchases a plan, points a domain, or sends real
> WhatsApp messages until the client has approved it. Everything below is
> preparation and documentation only.

## 1. What you need first (client-owned)

- A Hostinger VPS (KVM 2 or larger is comfortable) with the **Ubuntu** template.
- A domain or subdomain, e.g. `booking.oasisicecream.ae`, pointed at the VPS IP.
- A Meta WhatsApp Business account and phone number (see `03-meta-whatsapp-setup.md`).
- A decision on the database: the bundled PostgreSQL container is fine for a
  single-van MVP; a managed PostgreSQL is recommended as volume grows.

## 2. Point the domain

In the Hostinger DNS zone (or your DNS provider), create an `A` record:

| Type | Name | Value | TTL |
|---|---|---|---|
| A | booking | <VPS public IP> | 300 |

Wait for propagation before issuing TLS.

## 3. Prepare the VPS

Connect over SSH as root (Hostinger emails the credentials):

```bash
ssh root@<VPS public IP>

# Create a non-root user
adduser oasis
usermod -aG sudo oasis
rsync --archive --chown=oasis:oasis ~/.ssh /home/oasis

# Firewall: only SSH + HTTP(S)
apt update && apt upgrade -y
apt install -y ufw git
ufw allow OpenSSH
ufw allow 80
ufw allow 443
ufw enable
```

Log back in as `oasis` for the rest of the steps.

## 4. Install Docker Engine and Compose plugin

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
newgrp docker
docker --version && docker compose version
```

## 5. Get the code

```bash
sudo mkdir -p /opt/oasis && sudo chown $USER:$USER /opt/oasis
git clone <repository-url> /opt/oasis
cd /opt/oasis
```

For a private repo, create a deploy key on the VPS and add it to the GitHub repo.

## 6. Configure environment

```bash
cp .env.example .env
nano .env
```

Set at minimum:

```dotenv
APP_ENV=production
APP_NAME=Oasis Ice Cream Cafe
APP_BASE_URL=https://booking.oasisicecream.ae
SECRET_KEY=<long-random-string-at-least-32-chars>
DATABASE_URL=postgresql+psycopg://oasis:oasis@postgres:5432/oasis
AUTO_CREATE_SCHEMA=false
CORS_ORIGINS=https://booking.oasisicecream.ae
LOG_LEVEL=INFO

WHATSAPP_MODE=live
WHATSAPP_ACCESS_TOKEN=<meta token>
WHATSAPP_PHONE_NUMBER_ID=<meta phone number id>
WHATSAPP_BUSINESS_ACCOUNT_ID=<meta waba id>
WHATSAPP_APP_SECRET=<meta app secret>
WHATSAPP_VERIFY_TOKEN=<your webhook verify token>
WHATSAPP_REQUIRE_SIGNATURE=true

AI_PROVIDER=mock            # or openai_compatible with a key
AI_ENABLED=true

ADMIN_BOOTSTRAP_EMAIL=owner@oasisicecream.ae
ADMIN_BOOTSTRAP_PASSWORD=<strong one-time bootstrap password>
```

Because we renamed the compose database to `oasis`, either keep the default
`postgres` user/password in `docker-compose.yml`, or change both the compose
service and `DATABASE_URL` together. Change the default password before launch.

Generate a secret key:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

## 7. Start the stack

```bash
docker compose up --build -d
docker compose logs -f app
```

The app container runs `alembic upgrade head` before Uvicorn starts, so the
booking/dispatch schema is created automatically.

## 8. Migrate, seed and create the first admin

```bash
# If you want the Oasis demo zones/FAQs/drivers (replace drivers before launch)
docker compose exec app python -m backend.app.cli seed --force

# Create a real admin account
docker compose exec app python -m backend.app.cli create-admin \
  --email owner@oasisicecream.ae \
  --password '<strong password>' \
  --name 'Oasis Owner'
```

Remove `ADMIN_BOOTSTRAP_EMAIL`/`ADMIN_BOOTSTRAP_PASSWORD` from `.env` afterwards
(and rotate any password used during setup).

## 9. HTTPS reverse proxy with Caddy

Caddy issues and renews certificates automatically.

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

Create `/etc/caddy/Caddyfile`:

```caddyfile
booking.oasisicecream.ae {
    reverse_proxy 127.0.0.1:8000
    encode gzip
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "strict-origin-when-cross-origin"
    }
    log {
        output file /var/log/caddy/booking-access.log
    }
}
```

```bash
sudo systemctl reload caddy
sudo systemctl status caddy
```

To reduce the app's public surface, you may restrict `/docs` and `/redoc` at the
proxy. Keep `/webhooks/whatsapp` public so Meta can reach it.

## 10. Point Meta at the production webhook

In the Meta App dashboard, set the callback URL to
`https://booking.oasisicecream.ae/webhooks/whatsapp` and the verify token to your
`WHATSAPP_VERIFY_TOKEN`. Subscribe to the `messages` field. Verify Meta reaches
the endpoint and that `GET /health/ready` is green.

## 11. Verify

```bash
curl -s https://booking.oasisicecream.ae/health/ready | python3 -m json.tool
```

Then, from the browser:

1. `/chat` — send `Hi`, pick a language, and complete a booking.
2. `/admin` — sign in, confirm the booking appears and dispatch it.
3. `/driver` — sign in as the offered driver and accept the job.

## 12. Operations

**Backups**: back up PostgreSQL nightly and test a restore.

```bash
docker compose exec -T postgres pg_dump -U oasis oasis \
  | gzip > /opt/oasis/backups/oasis-$(date +%F).sql.gz
```

Add it to root's crontab and copy backups off-box. Back up `.env` in a secret
store too.

**Logs and monitoring**: `docker compose logs -f app` is structured JSON. Ship it
to your log platform, and alert on `/health/ready` failures and on repeated
`whatsapp_outbound_failed` entries.

**Updates**:

```bash
cd /opt/oasis
git pull
docker compose up --build -d
docker compose logs -f app
```

`alembic upgrade head` runs on boot, so migrations apply automatically.

**Containers restart on reboot** because compose sets no special policy; add
`restart: unless-stopped` to both services for unattended reboots, or manage the
stack with a small systemd unit.

## 13. Security checklist

- Keep `WHATSAPP_REQUIRE_SIGNATURE=true` and `APP_ENV=production`.
- Never expose `/docs` publicly unless intentionally needed.
- Use strong, unique admin and driver passwords; rotate any demo credentials.
- Replace the demo drivers (`+9715000000xx`) with real, consented staff before
  sending any live message.
- Review the admin audit log for actions taken.
- Keep the VPS patched (`apt upgrade`) and Docker current.
