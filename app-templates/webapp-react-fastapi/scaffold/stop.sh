#!/usr/bin/env bash
# Stops what ./start.sh started (the front end, the API and, when it runs, the Conductor worker) and waits until each
# has exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop web api worker
