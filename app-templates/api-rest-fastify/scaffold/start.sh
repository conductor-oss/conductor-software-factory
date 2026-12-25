#!/usr/bin/env bash
# Starts the API in the background on SQLite (no setup): ./start.sh, then ./stop.sh. ./start.sh --help lists the
# variables. API_PORT (18180) is where it listens; DATABASE_URL=postgres://... uses PostgreSQL instead of
# $DATA_DIR/app.db. DB_PORT is only docker compose's host port for its PostgreSQL. The Conductor worker process is
# `npm run worker` (it needs a Conductor server, CONDUCTOR_SERVER_URL).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if launch_running api; then echo "READY api http://127.0.0.1:${API_PORT:-18180}/healthz (already running)"; exit 0; fi
launch_port API_PORT 18180
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
launch_part api "http://127.0.0.1:$API_PORT/healthz" node_modules/.bin/tsx src/index.ts
