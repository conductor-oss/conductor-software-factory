#!/usr/bin/env bash
# Starts the web app in the background (gunicorn with config.settings.dev unless DJANGO_SETTINGS_MODULE says
# otherwise; its log in .run/web.log) and prints `READY web <url>` once it answers. SQLite under $DATA_DIR by default,
# created and migrated on first start; DATABASE_URL (postgres://...) overrides it. With CONDUCTOR_SERVER_URL set it
# also registers the workflows and starts the worker (.run/worker.log).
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
    uv pip install --quiet --python .venv/bin/python -r pyproject.toml
  else
    python3 -m venv .venv
    .venv/bin/python -c 'import tomllib; print("\n".join(tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"]))' \
      > .venv/requirements.txt
    .venv/bin/pip install --quiet -r .venv/requirements.txt
  fi
  touch .venv/.installed
fi

launch_running web || launch_port WEB_PORT 18120
export WEB_PORT="${WEB_PORT:-18120}" HOST="${HOST:-127.0.0.1}"
export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings.dev}"
# gunicorn applies the migrations before it serves (gunicorn.conf.py, on_starting).
launch_part web "http://127.0.0.1:$WEB_PORT/" .venv/bin/gunicorn

if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
  if .venv/bin/python manage.py register_workflows >>"$RUN_DIR/worker.log" 2>&1; then
    echo "workflows registered on $CONDUCTOR_SERVER_URL"
  else
    echo "note: the workflows could not be registered on $CONDUCTOR_SERVER_URL (.run/worker.log); the web app runs"
  fi
  if ! launch_running worker; then
    set -m
    ( exec .venv/bin/python manage.py run_worker ) >>"$RUN_DIR/worker.log" 2>&1 &
    echo $! > "$RUN_DIR/worker.pid"
    set +m
  fi
  echo "worker: running the workflows' tasks from $CONDUCTOR_SERVER_URL (log .run/worker.log)"
else
  echo "note: CONDUCTOR_SERVER_URL is not set, so no workflow runs: the pages work and a digest says so until it is (.env)"
fi
