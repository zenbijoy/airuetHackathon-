#!/bin/bash
# Night Watch — VPS deploy script
# Run ON the VPS as ubuntu, NOT on your laptop.
# Before running: in DuckDNS, set ruetbytecitybank.duckdns.org to THIS VPS IP
# (80.225.247.237), and wait 2-3 minutes for DNS to update.
# Usage: bash deploy-vps.sh
set -e
DOMAIN="ruetbytecitybank.duckdns.org"
APP_DIR="$HOME/nightwatch"
PORT=8000

echo "== 1. System packages =="
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip nginx certbot python3-certbot-nginx git curl

echo "== 2. Code (already on disk if deployed by GitHub Actions) =="
if [ -d "$APP_DIR/app" ]; then
  cd "$APP_DIR"
elif [ -d "$APP_DIR/.git" ]; then
  cd "$APP_DIR" && git pull origin main
else
  git clone https://github.com/zenbijoy/airuetHackathon-.git "$APP_DIR"
  cd "$APP_DIR"
fi
# NOTE: repo is private. If git clone asks for a password, use a GitHub
# Personal Access Token (classic, repo scope) as the password, or add your
# SSH key to GitHub first and clone with git@github.com:zenbijoy/airuetHackathon-.git

echo "== 3. Python venv =="
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo "== 4. Smoke test locally =="
(.venv/bin/python tests/test_night0_replay.py)

echo "== 5. systemd service (single worker, single process) =="
sudo tee /etc/systemd/system/nightwatch.service > /dev/null <<EOF
[Unit]
Description=Night Watch fraud rule engine
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port $PORT --workers 1
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable nightwatch
sudo systemctl restart nightwatch
sleep 3
curl -s http://127.0.0.1:$PORT/health; echo

echo "== 6. nginx reverse proxy =="
sudo tee /etc/nginx/sites-available/nightwatch > /dev/null <<EOF
server {
    listen 80;
    server_name $DOMAIN;
    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 10s;
    }
}
EOF
sudo ln -sf /etc/nginx/sites-available/nightwatch /etc/nginx/sites-enabled/nightwatch
sudo nginx -t
sudo systemctl reload nginx

echo "== 7. HTTPS with Let's Encrypt =="
sudo certbot --nginx -d $DOMAIN --non-interactive --agree-tos --register-unsafely-without-email --redirect
sudo systemctl reload nginx

echo "== 8. Verify public HTTPS =="
curl -s https://$DOMAIN/health; echo
echo "Base URL to submit: https://$DOMAIN"
echo "Keep this service running until 2026-12-12 22:00. Do NOT redeploy after 22:00 on 2026-12-10."
