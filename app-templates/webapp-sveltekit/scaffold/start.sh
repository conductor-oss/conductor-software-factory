#!/usr/bin/env bash
# Starts the app in the background and prints `READY web <url>` once it answers (./stop.sh stops it).
# The first run installs the dependencies. With no DATABASE_URL the data is in SQLite, $DATA_DIR/app.db, created and
# migrated on first start; DATABASE_URL=postgres://... uses PostgreSQL instead. The port is WEB_PORT (default
# 18150). DB_PORT is only docker compose's host port for its PostgreSQL. `./start.sh --help` lists every variable.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
launch_running web && { echo "READY web http://127.0.0.1:${WEB_PORT:-18150}/ (already running)"; exit 0; }
launch_port WEB_PORT 18150
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
# The SvelteKit dev server (vite.config.ts reads WEB_PORT): it shows the code as it is now, no build to go stale.
launch_part web "http://127.0.0.1:$WEB_PORT/" node_modules/.bin/vite dev --port "$WEB_PORT" --strictPort --host 127.0.0.1
