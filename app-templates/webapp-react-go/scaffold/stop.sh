#!/usr/bin/env bash
# Stops what ./start.sh started (the web server first, then the API), and waits until each has exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop web api
