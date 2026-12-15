#!/usr/bin/env bash
# One-time setup of a fresh Oracle Cloud Ubuntu server (Ampere A1, Always Free).
# Run on the server, from this folder:   sudo ./setup-server.sh
# Safe to run again: it skips what's already done and never overwrites existing secrets.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo ./setup-server.sh"; exit 1; }
TARGET_USER="${SUDO_USER:-ubuntu}"

echo "==> 1/6 System updates and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q ca-certificates curl git iptables-persistent unattended-upgrades >/dev/null
dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null

echo "==> 2/6 Docker"
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
usermod -aG docker "$TARGET_USER"
systemctl enable --now docker >/dev/null

echo "==> 3/6 Firewall (Oracle's Ubuntu image rejects almost everything by default)"
open_port() {  # proto port
  iptables -C INPUT -p "$1" -m state --state NEW -m "$1" --dport "$2" -j ACCEPT 2>/dev/null \
    || iptables -I INPUT 5 -p "$1" -m state --state NEW -m "$1" --dport "$2" -j ACCEPT
}
open_port tcp 80
open_port tcp 443
open_port udp 443
open_port tcp 3478
open_port udp 3478
open_port udp 49160:49400
netfilter-persistent save >/dev/null
echo "    Also open the same ports in the Oracle console (VCN → Security List) — see docs/deploy-oracle.md"

echo "==> 4/6 Secrets (.env)"
cd "$HERE"
[[ -f .env ]] || { cp env.example .env; chown "$TARGET_USER" .env; }
chmod 600 .env
gen() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
fill() {  # key value — only if currently empty
  if grep -qE "^$1=$" .env; then sed -i "s#^$1=\$#$1=$2#" .env; fi
}
fill POSTGRES_PASSWORD "$(gen 32)"
fill REDIS_PASSWORD "$(gen 32)"
fill TURN_SHARED_SECRET "$(gen 48)"
fill LOCATION_ENCRYPTION_KEY "$(python3 -c 'import base64,os;print(base64.b64encode(os.urandom(32)).decode())')"
fill DATA_ENCRYPTION_KEYS "1:$(python3 -c 'import base64,os;print(base64.b64encode(os.urandom(32)).decode())')"
fill DATA_INDEX_KEY "$(python3 -c 'import base64,os;print(base64.b64encode(os.urandom(32)).decode())')"
fill TURN_PRIVATE_IP "$(hostname -I | awk '{print $1}')"

echo "==> 5/6 Daily database backup (03:30, keeps 14 days, in infra/oracle/backups)"
mkdir -p backups && chown "$TARGET_USER" backups
cat > /etc/cron.d/foryou-backup <<CRON
30 3 * * * root cd $HERE && docker compose exec -T db pg_dump -U foryou -d foryou -Fc -f /backups/foryou-\$(date +\%F).dump && find $HERE/backups -name 'foryou-*.dump' -mtime +14 -delete
CRON

echo "==> 6/6 Check what you still need to fill in"
missing=()
for key in DOMAIN ACME_EMAIL TURN_PUBLIC_IP ADMIN_EMAIL SMTP_HOST SMTP_USERNAME SMTP_PASSWORD SMTP_FROM_EMAIL; do
  grep -qE "^$key=.+" .env || missing+=("$key")
done
if ((${#missing[@]})); then
  echo "    Edit $HERE/.env (nano .env) and fill: ${missing[*]}"
else
  echo "    .env is complete."
fi
echo
echo "Done. Log out and back in (for docker permissions), then run: ./deploy.sh"
