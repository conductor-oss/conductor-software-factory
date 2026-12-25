#!/usr/bin/env bash
# Stops what ./start.sh started (the front end, then the API, whose graceful shutdown finishes requests and tasks in
# flight), waiting until each has exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop web api
rm -f "$RUN_DIR/web.port" "$RUN_DIR/api.port"
