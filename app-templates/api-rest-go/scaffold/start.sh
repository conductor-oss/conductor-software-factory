#!/usr/bin/env bash
# Starts the service in the background and prints `READY api <url>` once it answers; ./stop.sh stops it.
# With no DATABASE_URL its data is SQLite at $DATA_DIR/app.db (.run/data), created and migrated on first start.
# DB_PORT (.env.example) is only the host port docker compose gives PostgreSQL; start.sh never starts a database.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if launch_running api; then echo "READY api http://127.0.0.1:${API_PORT:-18100}/api/v1/notes (already running; ./stop.sh stops it)"; exit 0; fi
command -v go >/dev/null 2>&1 || { echo "Go 1.25 or later is needed to build the service (https://go.dev/dl)" >&2; exit 1; }
launch_port API_PORT 18100
# The first build downloads the modules go.sum pins; later builds are incremental.
go build -o "$RUN_DIR/bin/server" ./cmd/server
launch_part api "http://127.0.0.1:$API_PORT/api/v1/notes" "$RUN_DIR/bin/server"
