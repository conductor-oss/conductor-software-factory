#!/usr/bin/env bash
# Starts the service in the background and prints `READY api <url>` once it answers; ./stop.sh stops it.
# It serves gRPC on GRPC_PORT and an HTTP health endpoint on HTTP_PORT (GET /healthz, GET /readyz): READY names the
# HTTP endpoint, which a plain HTTP probe can read. With no DATABASE_URL its data is SQLite at $DATA_DIR/app.db
# (.run/data), created and migrated on first start. DB_PORT (.env.example) is only the host port docker compose gives
# PostgreSQL; start.sh never starts a database.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if launch_running api; then
  echo "READY api http://127.0.0.1:${HTTP_PORT:-18201}/readyz (already running; gRPC on 127.0.0.1:${GRPC_PORT:-18200}; ./stop.sh stops it)"
  exit 0
fi
command -v go >/dev/null 2>&1 || { echo "Go 1.25 or later is needed to build the service (https://go.dev/dl)" >&2; exit 1; }
launch_port GRPC_PORT 18200
launch_port HTTP_PORT 18201
# gen/ is committed (make proto regenerates it from proto/), so the build needs no protoc.
go build -o "$RUN_DIR/bin/server" ./cmd/server
launch_part api "http://127.0.0.1:$HTTP_PORT/readyz" "$RUN_DIR/bin/server"
echo "gRPC on 127.0.0.1:$GRPC_PORT (grpc.health.v1 and reflection: grpcurl -plaintext 127.0.0.1:$GRPC_PORT list)"
