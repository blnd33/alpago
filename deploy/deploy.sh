#!/usr/bin/env bash
# Alpago — pull, install, migrate, restart. Run on the VPS as the deploy user:
#   bash /srv/alpago/deploy/deploy.sh
set -euo pipefail

APP_DIR="${APP_DIR:-/srv/alpago}"
BRANCH="${BRANCH:-main}"
SERVICE="${SERVICE:-alpago}"

cd "$APP_DIR"
echo "==> Updating code ($BRANCH)"
git fetch --quiet origin "$BRANCH"
git reset --hard "origin/$BRANCH"

echo "==> Python dependencies"
if [ ! -d .venv ]; then python3 -m venv .venv; fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt

echo "==> Database migrations"
export FLASK_ENV_NAME=production
.venv/bin/flask --app wsgi db upgrade
.venv/bin/flask --app wsgi seed

echo "==> Restarting $SERVICE"
sudo systemctl restart "$SERVICE"
sleep 2
systemctl is-active --quiet "$SERVICE" && echo "==> $SERVICE is running" || {
  echo "!! $SERVICE failed to start"; sudo journalctl -u "$SERVICE" -n 40 --no-pager; exit 1; }
