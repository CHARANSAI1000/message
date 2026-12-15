#!/usr/bin/env bash
# Build and (re)start the platform on the server. Run from this folder: ./deploy.sh
#   ./deploy.sh          — pull the latest code, rebuild, restart (database data is kept)
#   ./deploy.sh status   — show services and health
#   ./deploy.sh logs     — follow app logs
set -euo pipefail
cd "$(dirname "$0")"

case "${1:-up}" in
  status) docker compose ps; exit ;;
  logs) docker compose logs -f --tail 100 app; exit ;;
esac

[[ -f .env ]] || { echo "No .env — run: sudo ./setup-server.sh"; exit 1; }
for key in DOMAIN ACME_EMAIL TURN_PUBLIC_IP SMTP_HOST; do
  grep -qE "^$key=.+" .env || { echo "Fill $key in .env first (nano .env)"; exit 1; }
done

if git -C ../.. rev-parse --git-dir >/dev/null 2>&1; then
  echo "==> Updating code"
  git -C ../.. pull --ff-only
fi
echo "==> Building (first time takes a few minutes)"
docker compose build --pull app
echo "==> Starting"
docker compose up -d --remove-orphans
echo "==> Waiting for the app to be healthy"
for _ in $(seq 1 60); do
  [[ "$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q app)" 2>/dev/null)" == healthy ]] && break
  sleep 2
done
docker compose ps
domain="$(grep -E '^DOMAIN=' .env | cut -d= -f2-)"
echo
echo "Open https://$domain  (the first HTTPS certificate can take up to a minute)"
