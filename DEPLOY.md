# Night Watch — deployment

**Status: NOT deployed yet.** Submission deadline 2026-12-10 22:00 Dhaka.
The service must stay up until 2026-12-12 22:00 Dhaka. The grader needs a
public **HTTPS** base URL plus the GitHub repo
(`zenbijoy/airuetHackathon-`, private, branch `main`).

## ⚠️ Two blockers to check first

1. **DuckDNS IP mismatch.** `ruetbytecitybank.duckdns.org` currently resolves
   to **103.126.36.23**, while the Ubuntu VPS the user gave is
   **80.225.247.237** (that IP is the one `ruetskillbridge.duckdns.org`
   points to, checked 2026-12-10 19:46 Dhaka). Deploying on 80.225.247.237
   will NOT serve the bytecitybank domain unless either
   (a) DuckDNS for `ruetbytecitybank` is updated to `80.225.247.237`, or
   (b) you SSH to `103.126.36.23` instead.
2. **Outbound SSH from Muse is blocked** until the user enables it in Muse
   settings → Permissions → Direct network protocols → `ssh` from Deny to
   Ask. If it is still blocked, use Route B (free cloud host) instead.

## Route A — Ubuntu VPS (preferred for uptime; no sleep)

SSH in, then:

```bash
# 1. System + Python
sudo apt update && sudo apt install -y python3.12-venv git nginx certbot python3-certbot-nginx

# 2. Get the code (private repo: use a fine-grained PAT or deploy key)
cd /opt
sudo mkdir -p night-watch && sudo chown ubuntu:ubuntu night-watch
cd night-watch
git clone https://github.com/zenbijoy/airuetHackathon-.git app-src
cd app-src

# 3. Venv + deps
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. systemd unit
sudo tee /etc/systemd/system/night-watch.service > /dev/null << 'EOF'
[Unit]
Description=Night Watch fraud rule engine
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/night-watch/app-src
ExecStart=/opt/night-watch/app-src/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now night-watch
sudo systemctl status night-watch
curl -s http://127.0.0.1:8000/health   # expect {"status":"ok"}
```

### nginx + HTTPS (Let's Encrypt)

```bash
sudo tee /etc/nginx/sites-available/night-watch > /dev/null << 'EOF'
server {
    listen 80;
    server_name ruetbytecitybank.duckdns.org;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 30s;
    }
}
EOF
sudo ln -sf /etc/nginx/sites-available/night-watch /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx

# Certificate (only works once the domain resolves to THIS server)
sudo certbot --nginx -d ruetbytecitybank.duckdns.org --non-interactive --agree-tos -m you@example.com
curl -s https://ruetbytecitybank.duckdns.org/health   # expect {"status":"ok"}
```

Notes: keep exactly `--workers 1` (single process, in-memory sessions).
Restarting the service wipes all session state — do not restart between
2026-12-10 22:00 and 2026-12-12 22:00 unless the grader nights are over.
`certbot` auto-renews; the cert is valid 90 days.

## Route B — free cloud host from the GitHub repo (automatic HTTPS)

**Render (free tier), no SSH needed:**

1. https://dashboard.render.com → New → Web Service → connect GitHub
   `zenbijoy/airuetHackathon-` (private repo: grant Render access).
2. Runtime: **Docker**. The repo has a `Dockerfile`.
3. Start command override (Render sets `$PORT`, the Dockerfile hardcodes
   8000): `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
4. Instance type: Free. Deploy. The URL will be
   `https://<service>.onrender.com` — verify `GET /health`.
5. Submit that URL.

**Risks with Route B:** the free tier spins down after ~15 min idle; a cold
start can take 30–60 s (the grader waits up to 90 s for `/health`, so it
should still pass, but it is tight). Ping `/health` every few minutes from
2026-12-10 22:00 until 2026-12-12 22:00 to keep it warm, or prefer Route A.
Alternative with a similar free allowance: Fly.io (`fly launch`, Dockerfile
detected automatically, `fly deploy`).

## After deploying (either route)

```bash
curl -s https://<base-url>/health
# then run the Night 0 replay against the live URL before submitting
```
