#!/usr/bin/env bash
# Run the platform's PostgreSQL and Redis directly on this computer (no Docker).
#
#   scripts/local-services.sh start    # first run creates the database; afterwards just starts it
#   scripts/local-services.sh stop
#   scripts/local-services.sh status
#
# Data lives in platform/.local/ (git-ignored). Passwords and ports come from platform/.env.
# Uses PostgreSQL's own programs (PG_BIN) and Homebrew's redis-server. Your other PostgreSQL / Redis
# installations are not touched: this runs separate instances on DB_PORT and REDIS_PORT.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOCAL="$ROOT/.local"
PGDATA="$LOCAL/postgres"
PG_BIN="${PG_BIN:-}"
if [[ -z "$PG_BIN" ]]; then
  for dir in /Library/PostgreSQL/17/bin /Library/PostgreSQL/16/bin /opt/homebrew/opt/postgresql@17/bin \
             /opt/homebrew/opt/postgresql@16/bin /usr/local/opt/postgresql@16/bin; do
    [[ -x "$dir/pg_ctl" ]] && PG_BIN="$dir" && break
  done
fi
[[ -n "$PG_BIN" && -x "$PG_BIN/pg_ctl" ]] || { echo "PostgreSQL not found. Set PG_BIN=/path/to/postgresql/bin"; exit 1; }
REDIS_SERVER="$(command -v redis-server || true)"
TURN_SERVER_BIN="$(command -v turnserver || true)"   # optional: our own call relay (brew install coturn)
[[ -n "$REDIS_SERVER" ]] || { echo "redis-server not found (brew install redis)"; exit 1; }

[[ -f "$ROOT/.env" ]] || { echo "Missing $ROOT/.env — run: make env"; exit 1; }
# shellcheck disable=SC1091
set -a; source "$ROOT/.env"; set +a
DB_PORT="${DB_PORT:-5441}"
REDIS_PORT="${REDIS_PORT:-6390}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD missing in .env}"
: "${REDIS_PASSWORD:?REDIS_PASSWORD missing in .env}"
export PGPASSWORD="$POSTGRES_PASSWORD"
PSQL=("$PG_BIN/psql" -h localhost -p "$DB_PORT" -U messenger -v ON_ERROR_STOP=1 -q)

mkdir -p "$LOCAL"
chmod 700 "$LOCAL"

pg_running() { "$PG_BIN/pg_ctl" -D "$PGDATA" status >/dev/null 2>&1; }
redis_running() { [[ -f "$LOCAL/redis.pid" ]] && kill -0 "$(cat "$LOCAL/redis.pid")" 2>/dev/null; }
turn_running() { [[ -f "$LOCAL/turn.pid" ]] && kill -0 "$(cat "$LOCAL/turn.pid")" 2>/dev/null; }
TURN_SECRET="$(grep -E '^TURN_SHARED_SECRET=' "$ROOT/apps/api/.env" 2>/dev/null | cut -d= -f2- || true)"

ensure_database() {
  local name="$1"
  if ! "${PSQL[@]}" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$name'" | grep -q 1; then
    "$PG_BIN/createdb" -h localhost -p "$DB_PORT" -U messenger "$name"
    echo "  created database $name"
  fi
}

start_postgres() {
  if [[ ! -f "$PGDATA/PG_VERSION" ]]; then
    echo "Creating PostgreSQL data directory in .local/postgres (first run)…"
    local pwfile
    pwfile="$(mktemp)"; chmod 600 "$pwfile"
    printf '%s\n' "$POSTGRES_PASSWORD" > "$pwfile"
    "$PG_BIN/initdb" -D "$PGDATA" -U messenger --pwfile="$pwfile" --auth=scram-sha-256 -E UTF8 --locale=C >/dev/null
    rm -f "$pwfile"
  fi
  if pg_running; then
    echo "PostgreSQL already running on localhost:$DB_PORT"
  else
    # Listen on localhost only; Unix socket kept inside .local (not /tmp).
    "$PG_BIN/pg_ctl" -D "$PGDATA" -l "$LOCAL/postgres.log" -w \
      -o "-p $DB_PORT -c listen_addresses=localhost -k $LOCAL -c max_connections=200" start >/dev/null
    echo "PostgreSQL started on localhost:$DB_PORT (log: .local/postgres.log)"
  fi
  ensure_database messenger
  ensure_database messenger_test
}

start_redis() {
  if redis_running; then
    echo "Redis already running on localhost:$REDIS_PORT"
    return
  fi
  # Config file (mode 600) so the password isn't visible in the process list.
  umask 077
  cat > "$LOCAL/redis.conf" <<EOF
bind 127.0.0.1
port $REDIS_PORT
requirepass $REDIS_PASSWORD
save ""
appendonly no
maxmemory 256mb
maxmemory-policy volatile-lru
daemonize yes
pidfile $LOCAL/redis.pid
logfile $LOCAL/redis.log
dir $LOCAL
EOF
  "$REDIS_SERVER" "$LOCAL/redis.conf"
  for _ in $(seq 1 20); do redis_running && break; sleep 0.2; done
  redis_running && echo "Redis started on localhost:$REDIS_PORT (log: .local/redis.log)" || { echo "Redis failed to start; see .local/redis.log"; exit 1; }
}

start_turn() {
  if [[ -z "$TURN_SERVER_BIN" || -z "$TURN_SECRET" ]]; then
    echo "TURN relay: skipped (needs coturn installed and TURN_SHARED_SECRET in apps/api/.env)"
    return
  fi
  if turn_running; then echo "TURN relay already running on port 3478"; return; fi
  # DEVELOPMENT config: relays inside the local network are allowed (phones on your Wi-Fi, two browsers
  # on this Mac). Production uses infra/turn/turnserver.conf, which forbids relaying into private networks.
  umask 077
  cat > "$LOCAL/turnserver.conf" <<TURNCONF
listening-port=3478
min-port=49160
max-port=49200
use-auth-secret
static-auth-secret=$TURN_SECRET
realm=foryou.local
fingerprint
allow-loopback-peers
no-multicast-peers
no-tls
no-dtls
user-quota=12
total-quota=100
pidfile=$LOCAL/turn.pid
log-file=$LOCAL/turn.log
simple-log
no-software-attribute
TURNCONF
  "$TURN_SERVER_BIN" -c "$LOCAL/turnserver.conf" -o >/dev/null 2>&1 || true
  for _ in $(seq 1 25); do turn_running && break; sleep 0.2; done
  if turn_running; then echo "TURN relay (ours) started on port 3478 (log: .local/turn.log)"; else echo "TURN relay failed to start; see .local/turn.log"; fi
}

stop_all() {
  if pg_running; then "$PG_BIN/pg_ctl" -D "$PGDATA" -m fast -w stop >/dev/null && echo "PostgreSQL stopped"; else echo "PostgreSQL not running"; fi
  if redis_running; then kill "$(cat "$LOCAL/redis.pid")" && echo "Redis stopped"; else echo "Redis not running"; fi
  if turn_running; then kill "$(cat "$LOCAL/turn.pid")" && echo "TURN relay stopped"; fi
}

status() {
  if pg_running; then echo "PostgreSQL: running on localhost:$DB_PORT (data: .local/postgres)"; else echo "PostgreSQL: stopped"; fi
  if redis_running; then echo "Redis:      running on localhost:$REDIS_PORT"; else echo "Redis:      stopped"; fi
  if turn_running; then echo "TURN relay: running on port 3478 (ours)"; else echo "TURN relay: stopped"; fi
}

case "${1:-}" in
  start) start_postgres; start_redis; start_turn ;;
  stop) stop_all ;;
  status) status ;;
  ensure-test-db) ensure_database messenger_test ;;
  *) echo "usage: $0 start|stop|status"; exit 2 ;;
esac
