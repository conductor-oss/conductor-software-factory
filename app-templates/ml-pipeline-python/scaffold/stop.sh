#!/usr/bin/env bash
# Stops what ./start.sh started: a run in progress, the status page and the workers.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop run status workers
