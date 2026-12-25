#!/usr/bin/env bash
# ./start.sh: starts the app in the background and prints `READY web <url>` when it answers (./stop.sh stops it).
# The first time it installs the dependencies; it builds when there is no build or the sources changed since.
# Data: SQLite in $DATA_DIR/app.db (created and migrated when the server starts) unless DATABASE_URL names a
# PostgreSQL. Ports: WEB_PORT (18140). DB_PORT (18432) is docker compose's host port for its PostgreSQL.
# ./start.sh --help lists every variable; .env is read when there is one.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
export WEB_PORT="${WEB_PORT:-18140}" NUXT_TELEMETRY_DISABLED=1
launch_running web || launch_port WEB_PORT 18140
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
if [ ! -f .output/nitro.json ] || [ -n "$(find app server shared migrations nuxt.config.ts package.json -type f -newer .output/nitro.json 2>/dev/null | head -n 1)" ]; then
  node_modules/.bin/nuxt build
fi
# The built Nitro server reads its port and host from NITRO_PORT and NITRO_HOST.
NITRO_PORT="$WEB_PORT" NITRO_HOST=127.0.0.1 launch_part web "http://127.0.0.1:$WEB_PORT/" node .output/server/index.mjs
