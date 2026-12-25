#!/usr/bin/env bash
# ./stop.sh: stops what ./start.sh started and waits until it has exited; exits 0 when nothing runs.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop web
