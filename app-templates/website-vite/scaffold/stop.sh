#!/usr/bin/env bash
# Stops what ./start.sh started (the dev server's whole process group) and waits until it has exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop web
