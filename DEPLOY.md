# Deployment — DigitalOcean Droplet

This guide deploys the app on a single Ubuntu 22.04+ droplet with:
- PostgreSQL 14+ (managed or self-hosted)
- Nginx as reverse proxy
- Gunicorn for Flask
- Let's Encrypt for HTTPS
- Cron for the sync job

Estimated setup: 30–45 minutes.

---

## 1. Provision the droplet

- 2 GB RAM minimum (4 GB recommended if you self-host Postgres)
- Ubuntu 22.04 LTS
- Add your SSH key

```bash
ssh root@<DROPLET_IP>
adduser cis && usermod -aG sudo cis
rsync --archive --chown=cis:cis ~/.ssh /home/cis
```

Log in as `cis` from here on.

---

## 2. System packages

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3.11 python3.11-venv python3-pip \
                    postgresql postgresql-contrib \
                    nginx certbot python3-certbot-nginx \
                    git build-essential libpq-dev
```

---

## 3. PostgreSQL

Self-hosted on the droplet:

```bash
sudo -u postgres psql <<SQL
CREATE USER cis_user WITH PASSWORD 'strong-random-password';
CREATE DATABASE customer_intel OWNER cis_user;
GRANT ALL PRIVILEGES ON DATABASE customer_intel TO cis_user;
SQL
```

Or use **DigitalOcean Managed PostgreSQL** for production durability (recommended).
Take the connection string from the dashboard; it'll look like:
`postgresql://doadmin:...@db-postgresql-...ondigitalocean.com:25060/defaultdb?sslmode=require`.

---

## 4. App deployment

```bash
cd /home/cis
git clone <REPO_URL> customer-intelligence-system
cd customer-intelligence-system

python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
nano .env       # paste DATABASE_URL, Zoho creds, AC creds, set FLASK_ENV=production

psql "$DATABASE_URL" -f schema.sql
```

---

## 5. First sync (foreground, to watch)

```bash
python sync.py
```

Should complete in 5–30 min depending on data volume. Watch `logs/sync.log`.

---

## 6. systemd service for Gunicorn

```bash
sudo tee /etc/systemd/system/cis-web.service > /dev/null <<EOF
[Unit]
Description=Customer Intelligence — web
After=network.target postgresql.service

[Service]
User=cis
Group=cis
WorkingDirectory=/home/cis/customer-intelligence-system
EnvironmentFile=/home/cis/customer-intelligence-system/.env
ExecStart=/home/cis/customer-intelligence-system/venv/bin/gunicorn \
  --workers 3 --bind 127.0.0.1:8000 \
  --access-logfile /home/cis/customer-intelligence-system/logs/access.log \
  --error-logfile /home/cis/customer-intelligence-system/logs/error.log \
  wsgi:app
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now cis-web
sudo systemctl status cis-web
```

---

## 7. Nginx + HTTPS

```bash
sudo tee /etc/nginx/sites-available/cis > /dev/null <<EOF
server {
    listen 80;
    server_name your-domain.com;

    client_max_body_size 10M;

    location /static/ {
        alias /home/cis/customer-intelligence-system/app/static/;
        expires 1d;
        add_header Cache-Control "public, immutable";
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 90s;
    }
}
EOF

sudo ln -s /etc/nginx/sites-available/cis /etc/nginx/sites-enabled/cis
sudo rm /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

# HTTPS
sudo certbot --nginx -d your-domain.com --redirect --agree-tos -m you@example.com
```

---

## 8. Cron — sync every 4 hours

```bash
crontab -e
```

Add:

```
0 */4 * * * cd /home/cis/customer-intelligence-system && /home/cis/customer-intelligence-system/venv/bin/python sync.py >> logs/sync.log 2>&1
```

---

## 9. Verify

```bash
curl https://your-domain.com/healthz
# Should return: {"db":"ok","zoho":"configured","activecampaign":"ok"}
```

Open the site, run a filter, push a test segment with a throwaway tag.

---

## Upgrades

```bash
cd /home/cis/customer-intelligence-system
git pull
source venv/bin/activate
pip install -r requirements.txt
psql "$DATABASE_URL" -f schema.sql    # idempotent — safe to re-run
sudo systemctl restart cis-web
```

---

## Troubleshooting

| Symptom | Check |
|---|---|
| 502 Bad Gateway | `sudo systemctl status cis-web` and `journalctl -u cis-web -n 50` |
| Sync silently fails | `tail -100 logs/sync.log` |
| Zoho 401 errors | Refresh token may be revoked — regenerate via Self Client |
| AC push returns 403 | Check `ACTIVECAMPAIGN_API_URL` and key in `.env`, then restart cis-web |
| DB connection refused | Verify `DATABASE_URL` and `pg_hba.conf` (if self-hosted) |
