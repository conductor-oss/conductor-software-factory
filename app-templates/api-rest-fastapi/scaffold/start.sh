#!/usr/bin/env bash
# Starts the API in the background on SQLite (no setup) and prints `READY api <url>`; ./stop.sh stops it.
# The first run makes .venv and installs the exact pins. With CONDUCTOR_SERVER_URL set it also registers workflows/
# and starts the Conductor worker; without it the API runs and a digest answers 503.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if [ ! -x .venv/bin/app ]; then
  echo "installing (first run): .venv with the exact pins"
  uv venv --quiet --allow-existing --python "${PYTHON_VERSION:-3.12}" .venv
  uv pip install --quiet --python .venv/bin/python -e .
fi
launch_running api || launch_port API_PORT 18100
export API_PORT="${API_PORT:-18100}" HOST="${HOST:-127.0.0.1}"
launch_part api "http://127.0.0.1:$API_PORT/healthz" .venv/bin/app
if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
  if launch_running worker; then
    echo "worker already running (log .run/worker.log)"
  else
    .venv/bin/app-register-workflows || echo "note: workflows/ not registered (above); the worker polls anyway"
    set -m
    .venv/bin/app-worker >"$RUN_DIR/worker.log" 2>&1 &
    echo $! > "$RUN_DIR/worker.pid"
    set +m
    echo "worker polling $CONDUCTOR_SERVER_URL for this app's tasks (log .run/worker.log)"
  fi
else
  echo "note: CONDUCTOR_SERVER_URL is not set: the API runs, workflows do not (a digest answers 503); set it to run them"
fi
