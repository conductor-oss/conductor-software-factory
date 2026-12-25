#!/usr/bin/env bash
# Stops what ./start.sh started: the harness and its workers (one process group).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop agent
