#!/bin/sh
# Runs a command against a throwaway PostgreSQL, removed afterwards: scripts/with-postgres.sh <command> [args...]
# The command sees DATABASE_URL (postgres://...), JDBC_DATABASE_URL (jdbc:postgresql://...) and PGHOST, PGPORT,
# PGUSER, PGDATABASE. Every test or check that needs a database runs under this script; none starts its own.
set -eu
if ! command -v initdb >/dev/null 2>&1; then
  for d in /opt/homebrew/opt/postgresql*/bin /usr/local/opt/postgresql*/bin /usr/lib/postgresql/*/bin; do
    [ -x "$d/initdb" ] && PATH="$d:$PATH" && break
  done
fi
command -v initdb >/dev/null 2>&1 || { echo "NOT RUN: PostgreSQL (initdb, pg_ctl) is not installed" >&2; exit 2; }
# A Unix socket path is limited to about 100 bytes: a deep TMPDIR (a worktree's own) makes pg_ctl fail to start.
base=${TMPDIR:-/tmp}
[ ${#base} -le 40 ] || base=/tmp
dir=$(mktemp -d "$base/pg.XXXXXX")
port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
cleanup() { pg_ctl -D "$dir/data" -m fast stop >/dev/null 2>&1 || true; rm -rf "$dir"; }
trap cleanup EXIT INT TERM
initdb -D "$dir/data" -U app -A trust -E UTF8 >"$dir/initdb.log" 2>&1 || { cat "$dir/initdb.log" >&2; exit 1; }
pg_ctl -D "$dir/data" -w -l "$dir/server.log" -o "-p $port -c listen_addresses=127.0.0.1 -k $dir" start >/dev/null \
  || { cat "$dir/server.log" >&2; exit 1; }
createdb -h 127.0.0.1 -p "$port" -U app app
export DATABASE_URL="postgres://app@127.0.0.1:$port/app" JDBC_DATABASE_URL="jdbc:postgresql://127.0.0.1:$port/app"
export PGHOST=127.0.0.1 PGPORT="$port" PGUSER=app PGDATABASE=app
"$@"
