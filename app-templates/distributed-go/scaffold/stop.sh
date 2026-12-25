#!/usr/bin/env bash
# Stops every node ./start.sh started, and waits until each has exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop n1 n2 n3
