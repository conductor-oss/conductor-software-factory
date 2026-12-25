#!/usr/bin/env bash
# Stops the web server ./start.sh started, and waits until it has exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop web
