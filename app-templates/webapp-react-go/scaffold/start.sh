#!/usr/bin/env bash
# Starts the API (Go, api/) and the web front end (React + Vite, web/) in the background, and prints
# `READY <part> <url>` for each once it answers; ./stop.sh stops both. The first start installs what is missing (the
# Go modules, web/node_modules). With no DATABASE_URL the API keeps its data in SQLite at $DATA_DIR/app.db
# (.run/data), created and migrated on first start. DB_PORT (.env.example) is only the host port docker compose gives
# PostgreSQL; start.sh never starts a database.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
need() { command -v "$1" >/dev/null 2>&1 || { echo "$2" >&2; exit 1; }; }
export API_PORT="${API_PORT:-18100}" WEB_PORT="${WEB_PORT:-18120}"

if ! launch_running api; then
  need go "Go 1.25 or later is needed to build the API (https://go.dev/dl)"
  launch_port API_PORT 18100
  (cd api && go build -o "$RUN_DIR/bin/server" ./cmd/server)
fi
if ! launch_running web; then
  need npm "Node.js 22 or later (with npm) is needed for the web front end (https://nodejs.org)"
  launch_port WEB_PORT 18120
  [ web/node_modules/.package-lock.json -nt web/package-lock.json ] || npm --prefix web ci --no-audit --no-fund
fi
launch_part api "http://127.0.0.1:$API_PORT/api/v1/notes" "$RUN_DIR/bin/server"
# The Vite dev server: it forwards /api to API_PORT (web/vite.config.ts), so the page and the API share one origin.
launch_part web "http://127.0.0.1:$WEB_PORT/" npm --prefix web run dev
