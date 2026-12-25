#!/usr/bin/env bash
# Stops what start.sh started (the web app and, when it ran, the worker) and waits until they have exited.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
launch_env
launch_stop worker web
