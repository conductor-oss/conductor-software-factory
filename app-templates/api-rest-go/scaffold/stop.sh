#!/usr/bin/env bash
# Stops what ./start.sh started, and waits until it has exited (in-flight requests and tasks finish first).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop api
