#!/usr/bin/env bash
# Starts the API in the background on SQLite (no setup): ./start.sh, then ./stop.sh. ./start.sh --help lists the
# variables. API_PORT (18190) is where it listens; DATABASE_URL=postgres://... uses PostgreSQL instead of
# $DATA_DIR/app.db. DB_PORT is only docker compose's host port for its PostgreSQL. The Conductor worker process is
# `npm run worker` (it needs a Conductor server, CONDUCTOR_SERVER_URL).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if launch_running api; then echo "READY api http://127.0.0.1:${API_PORT:-18190}/healthz (already running)"; exit 0; fi
launch_port API_PORT 18190
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
# Nest injects by decorator metadata, which tsc writes: the process runs the build, made again when src/ changed.
if [ ! -f dist/main.js ] || [ -n "$(find src -type f -newer dist/main.js -print -quit)" ]; then
  node_modules/.bin/tsc -p tsconfig.build.json
fi
launch_part api "http://127.0.0.1:$API_PORT/healthz" node --enable-source-maps dist/main.js
