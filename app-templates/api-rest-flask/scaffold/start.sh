#!/usr/bin/env bash
# Starts the API in the background (gunicorn; its log in .run/api.log) and prints `READY api <url>` once it answers.
# SQLite under $DATA_DIR by default, created and migrated on first start; DATABASE_URL (postgres://...) overrides it.
# With CONDUCTOR_SERVER_URL set it also registers the workflows and starts the worker (.run/worker.log).
# ./start.sh --help lists the variables; ./stop.sh stops everything.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env

# Install the exact pins the first time (and again when pyproject.toml changes).
if [ ! -x .venv/bin/gunicorn ] || [ pyproject.toml -nt .venv/.installed ]; then
  echo "installing the app into .venv ..."
  if command -v uv >/dev/null 2>&1; then
    uv venv --quiet --allow-existing --python "${PYTHON_VERSION:-3.12}" .venv
    uv pip install --quiet --python .venv/bin/python -e .
  else
    python3 -m venv .venv && .venv/bin/pip install --quiet -e .
  fi
  touch .venv/.installed
fi

launch_running api || launch_port API_PORT 18110
export API_PORT="${API_PORT:-18110}" HOST="${HOST:-127.0.0.1}"
launch_part api "http://127.0.0.1:$API_PORT/healthz" .venv/bin/gunicorn

if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
  if .venv/bin/app-register-workflows >>"$RUN_DIR/worker.log" 2>&1; then
    echo "workflows registered on $CONDUCTOR_SERVER_URL"
  else
    echo "note: the workflows could not be registered on $CONDUCTOR_SERVER_URL (.run/worker.log); the API runs"
  fi
  if ! launch_running worker; then
    set -m
    ( exec .venv/bin/app-worker ) >>"$RUN_DIR/worker.log" 2>&1 &
    echo $! > "$RUN_DIR/worker.pid"
    set +m
  fi
  echo "worker: running the workflows' tasks from $CONDUCTOR_SERVER_URL (log .run/worker.log)"
else
  echo "note: CONDUCTOR_SERVER_URL is not set, so no workflow runs: the API answers and a digest is a 503 until it is (.env)"
fi
