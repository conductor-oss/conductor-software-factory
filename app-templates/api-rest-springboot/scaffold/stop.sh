#!/usr/bin/env bash
# Stops what ./start.sh started, waiting until it has exited (graceful shutdown finishes requests and tasks in flight).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop api
rm -f "$RUN_DIR/api.port"
