#!/usr/bin/env bash
# Starts the app in the background, the API (api/) on SQLite with no setup and the front end (web/), and prints
# `READY api <url>` and `READY web <url>`; ./stop.sh stops them. The first run installs what is missing (api/.venv
# with the exact pins, web/node_modules from the lockfile). With CONDUCTOR_SERVER_URL set it also registers
# api/workflows/ and starts the Conductor worker; without it the app runs and a digest answers 503.
# DB_PORT (.env.example) is docker compose's host port for PostgreSQL; this script does not start PostgreSQL.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if [ ! -x api/.venv/bin/app ]; then
  echo "installing the API (first run): api/.venv with the exact pins"
  uv venv --quiet --allow-existing --python "${PYTHON_VERSION:-3.12}" api/.venv
  uv pip install --quiet --python api/.venv/bin/python -e ./api
fi
if [ ! -x web/node_modules/.bin/vite ]; then
  echo "installing the front end (first run): web/node_modules from the lockfile"
  (cd web && npm ci --no-audit --no-fund --loglevel=error)
fi
launch_running api || launch_port API_PORT 18171
launch_running web || launch_port WEB_PORT 18170
export API_PORT="${API_PORT:-18171}" WEB_PORT="${WEB_PORT:-18170}" HOST="${HOST:-127.0.0.1}"
launch_part api "http://127.0.0.1:$API_PORT/healthz" api/.venv/bin/app
launch_part web "http://127.0.0.1:$WEB_PORT/" sh -c 'cd web && exec node_modules/.bin/vite'
if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
  if launch_running worker; then
    echo "worker already running (log .run/worker.log)"
  else
    (cd api && .venv/bin/app-register-workflows) || echo "note: api/workflows/ not registered (above); the worker polls anyway"
    set -m
    api/.venv/bin/app-worker >"$RUN_DIR/worker.log" 2>&1 &
    echo $! > "$RUN_DIR/worker.pid"
    set +m
    echo "worker polling $CONDUCTOR_SERVER_URL for this app's tasks (log .run/worker.log)"
  fi
else
  echo "note: CONDUCTOR_SERVER_URL is not set: the app runs, workflows do not (a digest answers 503); set it to run them"
fi
