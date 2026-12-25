#!/usr/bin/env bash
# Starts the harness in the background (its status endpoint on AGENT_PORT and, when CONDUCTOR_SERVER_URL is set, its
# workers, after registering the workflows) and waits until it answers. ./stop.sh stops it.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if ! launch_running agent; then
  if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "import conductor" 2>/dev/null; then
    echo "installing (first start): uv sync"
    uv sync --quiet --python "${PYTHON_VERSION:-3.12}"
  fi
  launch_port AGENT_PORT 18160
  if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
    if sh scripts/register.sh; then
      echo "workflows: registered on $CONDUCTOR_SERVER_URL; the workers poll it (scripts/run.sh \"<goal>\" starts the agent)"
    else
      echo "workflows: could not register on $CONDUCTOR_SERVER_URL (above); the workers poll it and run once it answers and scripts/register.sh has run"
    fi
  else
    echo "workflows: CONDUCTOR_SERVER_URL is not set, so no worker polls and no workflow runs; the harness still answers."
    echo "           Set it (environment or .env) and run ./stop.sh && ./start.sh to register the workflows and start the workers."
  fi
fi
export AGENT_PORT="${AGENT_PORT:-18160}" AGENT_HOST="${AGENT_HOST:-127.0.0.1}"
launch_part agent "http://127.0.0.1:$AGENT_PORT/healthz" .venv/bin/python -m harness.serve
