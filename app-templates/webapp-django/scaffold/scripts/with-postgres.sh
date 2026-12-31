#!/bin/sh
# Runs a command against a throwaway PostgreSQL, removed afterwards: scripts/with-postgres.sh <command> [args...]
# The command sees DATABASE_URL (postgres://...), JDBC_DATABASE_URL (jdbc:postgresql://...) and PGHOST, PGPORT,
# PGUSER, PGPASSWORD, PGDATABASE. Every test or check that needs PostgreSQL runs under this script; none starts its own.
# It never binds host port 5432 (a developer's own PostgreSQL is likely there): the port is a free one the OS picks.
# Docker (postgres:16.11) when it runs here, else a local initdb/pg_ctl.
set -eu
# Use a fresh URL-safe password for each disposable database.
POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
export POSTGRES_PASSWORD

run() {
  export DATABASE_URL="postgres://app:$POSTGRES_PASSWORD@127.0.0.1:$port/app" JDBC_DATABASE_URL="jdbc:postgresql://127.0.0.1:$port/app"
  export PGHOST=127.0.0.1 PGPORT="$port" PGUSER=app PGPASSWORD="$POSTGRES_PASSWORD" PGDATABASE=app
  "$@"
}

if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  port=$(python3 "$(dirname "$0")/csf-port")
  name="with-postgres-$$-$port"
  docker run -d --rm --name "$name" -e POSTGRES_USER=app -e POSTGRES_PASSWORD -e POSTGRES_DB=app \
    -p "127.0.0.1:$port:5432" postgres:16.11 >/dev/null
  trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT INT TERM
  # Ready once the server answers on TCP inside the container (the image's first-start setup listens on no TCP port).
  deadline=$(( $(date +%s) + 300 )); progress=$(( $(date +%s) + 10 ))
  until docker exec "$name" pg_isready -q -h 127.0.0.1 -U app -d app 2>/dev/null; do
    now=$(date +%s)
    if [ "$now" -ge "$deadline" ]; then echo "service startup deadline exceeded" >&2; exit 1; fi
    if [ "$now" -ge "$progress" ]; then echo "waiting for service readiness" >&2; progress=$((now + 10)); fi
    docker inspect "$name" >/dev/null 2>&1 || { echo "the PostgreSQL container exited" >&2; exit 1; }
    sleep 0.5
  done
  run "$@"
  exit $?
fi

if ! command -v initdb >/dev/null 2>&1; then
  for d in /opt/homebrew/opt/postgresql*/bin /usr/local/opt/postgresql*/bin /usr/lib/postgresql/*/bin; do
    [ -x "$d/initdb" ] && PATH="$d:$PATH" && break
  done
fi
command -v initdb >/dev/null 2>&1 || { echo "NOT RUN: neither Docker nor PostgreSQL (initdb, pg_ctl) is here" >&2; exit 2; }
# A Unix socket path is limited to about 100 bytes: a deep TMPDIR (a worktree's own) makes pg_ctl fail to start.
base=${TMPDIR:-/tmp}
[ ${#base} -le 40 ] || base=/tmp
dir=$(mktemp -d "$base/pg.XXXXXX")
port=$(python3 "$(dirname "$0")/csf-port")
cleanup() { pg_ctl -D "$dir/data" -m fast stop >/dev/null 2>&1 || true; rm -rf "$dir"; }
trap cleanup EXIT INT TERM
echo "$POSTGRES_PASSWORD" > "$dir/pw"
initdb -D "$dir/data" -U app --pwfile="$dir/pw" -A trust -E UTF8 >"$dir/initdb.log" 2>&1 || { cat "$dir/initdb.log" >&2; exit 1; }
pg_ctl -D "$dir/data" -w -t 300 -l "$dir/server.log" -o "-p $port -c listen_addresses=127.0.0.1 -k $dir" start >/dev/null \
  || { cat "$dir/server.log" >&2; exit 1; }
createdb -h 127.0.0.1 -p "$port" -U app app
run "$@"
