#!/bin/sh
# Runs a command against a throwaway PostgreSQL, removed afterwards: scripts/with-postgres.sh <command> [args...]
# The command sees DATABASE_URL (postgres://...), JDBC_DATABASE_URL (jdbc:postgresql://...) and PGHOST, PGPORT,
# PGUSER, PGDATABASE. Every test or check that needs a database runs under this script; none starts its own.
# It uses the local PostgreSQL (initdb, pg_ctl) when there is one, else Docker. Either way it listens on a free port
# from 18400-18999, never on 5432: a developer's own PostgreSQL is usually there.
set -eu
# Use a fresh URL-safe password for each disposable database.
unset PGPASSWORD
POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
export POSTGRES_PASSWORD
free_port() {
  python3 -c 'import random, socket
start = random.randrange(600)   # a random start: two checks running side by side do not race for one port
for p in [18400 + (start + i) % 600 for i in range(600)]:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p)); print(p); break
    except OSError: pass
    finally: s.close()'
}
if ! command -v initdb >/dev/null 2>&1; then
  for d in /opt/homebrew/opt/postgresql*/bin /usr/local/opt/postgresql*/bin /usr/lib/postgresql/*/bin; do
    [ -x "$d/initdb" ] && PATH="$d:$PATH" && break
  done
fi
port=$(free_port)
if command -v initdb >/dev/null 2>&1; then
  # A Unix socket path is limited to about 100 bytes: a deep TMPDIR (a worktree's own) makes pg_ctl fail to start.
  base=${TMPDIR:-/tmp}
  [ ${#base} -le 40 ] || base=/tmp
  dir=$(mktemp -d "$base/pg.XXXXXX")
  cleanup() { pg_ctl -D "$dir/data" -m fast stop >/dev/null 2>&1 || true; rm -rf "$dir"; }
  trap cleanup EXIT INT TERM
  initdb -D "$dir/data" -U app -A trust -E UTF8 >"$dir/initdb.log" 2>&1 || { cat "$dir/initdb.log" >&2; exit 1; }
  pg_ctl -D "$dir/data" -w -l "$dir/server.log" -o "-p $port -c listen_addresses=127.0.0.1 -k $dir" start >/dev/null \
    || { cat "$dir/server.log" >&2; exit 1; }
  createdb -h 127.0.0.1 -p "$port" -U app app
elif command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  name="with-postgres-$$"
  cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
  trap cleanup EXIT INT TERM
  export PGPASSWORD="$POSTGRES_PASSWORD"
  docker run -d --rm --name "$name" -e POSTGRES_USER=app -e POSTGRES_PASSWORD -e POSTGRES_DB=app \
    -p "127.0.0.1:$port:5432" postgres:16.11-alpine >/dev/null
  # Ready when it accepts a query over TCP (the image restarts the server once after its first init).
  until docker exec -e PGPASSWORD "$name" psql -h 127.0.0.1 -U app -d app -c 'select 1' >/dev/null 2>&1; do
    docker inspect "$name" >/dev/null 2>&1 || { echo "the PostgreSQL container exited" >&2; exit 1; }
    sleep 0.5
  done
else
  echo "NOT RUN: neither PostgreSQL (initdb, pg_ctl) nor Docker is available" >&2
  exit 2
fi
export DATABASE_URL="postgres://app${PGPASSWORD:+:$PGPASSWORD}@127.0.0.1:$port/app" JDBC_DATABASE_URL="jdbc:postgresql://127.0.0.1:$port/app"
export PGHOST=127.0.0.1 PGPORT="$port" PGUSER=app PGDATABASE=app
"$@"
