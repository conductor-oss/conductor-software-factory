#!/usr/bin/env bash
# Starts the app in the background: the API (server/, on API_PORT) and the front end (web/, Vite on WEB_PORT, which
# sends /api to the API). Data: SQLite in $DATA_DIR/app.db, created and migrated on first start, unless DATABASE_URL
# names a PostgreSQL. Logs and process ids in .run/. ./stop.sh stops it; ./start.sh --help lists the variables.
# DB_PORT is not used here: it is the host port docker compose gives PostgreSQL.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
# A part already running keeps its port (launch_part then says it is running); a new one refuses a port in use.
if launch_running api; then export API_PORT="${API_PORT:-18100}"; else launch_port API_PORT 18100; fi
if launch_running web; then export WEB_PORT="${WEB_PORT:-18120}"; else launch_port WEB_PORT 18120; fi
# Installs what is missing the first time (both workspaces, one install).
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
launch_part api "http://127.0.0.1:$API_PORT/healthz" node_modules/.bin/tsx server/src/index.ts
launch_part web "http://127.0.0.1:$WEB_PORT/" node_modules/.bin/vite web --port "$WEB_PORT" --strictPort --host 127.0.0.1
