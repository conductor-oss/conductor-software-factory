#!/usr/bin/env bash
# Bootstrap and run the Conductor Software Factory.
#
#   ./run.sh             start the console and workers on this laptop
#   ./run.sh setup       install worker dependencies only
#   ./run.sh register    register/update definitions
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$ROOT"
case "${1:-run}" in
  -h|--help|help) sed -n '2,6p' "$ROOT/run.sh"; exit 0 ;;
esac

# Load operator defaults while preserving explicit process environment values.
# shellcheck disable=SC1091
. "$ROOT/scripts/conductor_env.sh"
load_harness_environment "$ROOT/.env"
WORKER_PY="workers/.venv/bin/python"
# uv provisions PY_VERSION itself, so venvs never fall back to the system
# python3 (which lacks claude-agent-sdk wheels on older interpreters).
UV=uv
PY_VERSION=3.13

require() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "ERROR: '$1' is required" >&2
    exit 1
  }
}

ensure_server() {
  local probe_output http_code has_auth=false server_type port
  probe_output=$(mktemp)
  if conductor workflow list >"$probe_output" 2>&1; then
    rm -f "$probe_output"
    return
  fi

  # A failed authenticated operation does not mean the server is absent. Probe transport
  # reachability separately: any HTTP response (including 401/403/5xx) proves a server exists.
  http_code=$(curl --max-time 2 --silent --show-error --output /dev/null --write-out '%{http_code}' \
    "${CONDUCTOR_SERVER_URL%/}/metadata/workflow" 2>/dev/null) || http_code=""
  if [ -n "$http_code" ] && [ "$http_code" != "000" ]; then
    if [ "$http_code" = "401" ] || [ "$http_code" = "403" ] || \
       grep -Eiq '(^|[^0-9])(401|403)([^0-9]|$)|unauthorized|forbidden' "$probe_output"; then
      echo "ERROR: Conductor server is reachable at $CONDUCTOR_SERVER_URL, but authentication/authorization failed." >&2
      echo "       Check CONDUCTOR_AUTH_KEY and CONDUCTOR_AUTH_SECRET (or CONDUCTOR_AUTH_TOKEN)." >&2
    else
      echo "ERROR: Conductor server is reachable at $CONDUCTOR_SERVER_URL (HTTP $http_code)," >&2
      echo "       but 'conductor workflow list' failed. Run that command directly for details." >&2
    fi
    rm -f "$probe_output"
    exit 1
  fi
  rm -f "$probe_output"

  if [ -n "${CONDUCTOR_AUTH_KEY:-}" ] || [ -n "${CONDUCTOR_AUTH_SECRET:-}" ] || \
     [ -n "${CONDUCTOR_AUTH_TOKEN:-}" ]; then
    has_auth=true
  fi
  server_type=$(printf '%s' "${CONDUCTOR_SERVER_TYPE:-OSS}" | tr '[:upper:]' '[:lower:]')
  if [ "$has_auth" = true ] || [ "$server_type" = "enterprise" ]; then
    echo "ERROR: Configured Enterprise/authenticated Conductor server is unreachable: $CONDUCTOR_SERVER_URL" >&2
    echo "       Refusing to start a local OSS server in its place." >&2
    exit 1
  fi

  case "$CONDUCTOR_SERVER_URL" in
    http://localhost:*|http://127.0.0.1:*)
      if [ "${CONDUCTOR_BACKEND:-sqlite}" = "postgres" ]; then
        require docker
        echo "[software-factory] starting Postgres-backed Conductor server (docker compose)…"
        docker compose -f docker-compose.postgres.yml up -d --wait --wait-timeout 300
      else
        echo "[software-factory] starting local Conductor server…"
        if [[ ! $CONDUCTOR_SERVER_URL =~ ^http://(localhost|127\.0\.0\.1):([0-9]+)/api/?$ ]]; then
          echo 'Expected a local Conductor API URL such as http://localhost:8080/api.' >&2
          exit 1
        fi
        port=${BASH_REMATCH[2]}
        export CONDUCTOR_A2A_SERVER_ENABLED=true CONDUCTOR_A2A_SERVER_EXPOSE_ALL=false SERVER_ADDRESS=127.0.0.1
        if [[ $port == 8080 ]]; then conductor server start; else conductor server start --port "$port"; fi
      fi
      ;;
    *)
      echo "ERROR: Conductor server is unreachable: $CONDUCTOR_SERVER_URL" >&2
      exit 1
      ;;
  esac
  conductor workflow list >/dev/null
}

setup_workers() {
  require uv
  if [ ! -x "$WORKER_PY" ]; then
    echo "[software-factory] creating worker environment…"
    "$UV" venv --python "$PY_VERSION" workers/.venv
  fi
  "$UV" pip install -q --prerelease=explicit --python "$WORKER_PY" -r workers/requirements.txt
}

register() {
  require conductor
  require curl
  require jq
  ensure_server
  ./workers/register.sh "$@"
}

prepare_database() {
  if [[ ${FACTORY_STORAGE:-sqlite} == postgres && -z ${FACTORY_PG_DSN:-}${SWARM_BLACKBOARD_PG_DSN:-} ]]; then
    require psql
    require createdb
    local exists
    exists=$(psql -X -Aqt -h localhost -d postgres -c "SELECT 1 FROM pg_database WHERE datname='software_factory'") || {
      echo 'Start local PostgreSQL, or set FACTORY_PG_DSN to an existing factory database.' >&2
      return 1
    }
    if [[ $exists != 1 ]]; then createdb -h localhost software_factory; fi
  fi
  PYTHONPATH=workers console/.venv/bin/python -c 'from common.factory_db import description; print("[software-factory] storage:", description())'
}

start_stack() {
  local port=${PORT:-8750}
  console/.venv/bin/python - "$port" <<'PY'
import socket, sys
with socket.socket() as sock:
    try:
        if not 1 <= int(sys.argv[1]) <= 65535:
            raise ValueError('expected a port from 1 to 65535')
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1', int(sys.argv[1])))
    except (OverflowError, ValueError, OSError) as exc:
        sys.exit(f'Cannot start the console on port {sys.argv[1]}: {exc}. Use PORT to choose another.')
PY
  prepare_database
  setup_workers
  register "${3:-}"
  local console_pid='' worker_pid=''
  stop_stack() {
    trap - EXIT INT TERM
    for pid in "$console_pid" "$worker_pid"; do
      if [[ -n $pid ]]; then kill -TERM "$pid" 2>/dev/null || true; fi
    done
    wait || true
  }
  trap stop_stack EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  console/.venv/bin/python -m "${1:-console.app}" --port "$port" &
  console_pid=$!
  env -u PORT WORKER_RELOAD_ON_CHANGE=false CSF_CONSOLE_PORT="$port" "${2:-./start_workers.sh}" &
  worker_pid=$!
  echo "[software-factory] Console: http://localhost:$port — Ctrl-C stops the console and workers."
  while kill -0 "$console_pid" 2>/dev/null && kill -0 "$worker_pid" 2>/dev/null; do sleep 1; done
  echo '[software-factory] A service exited; stopping this launcher’s other service.' >&2
  exit 1
}

# A distribution can source this bootstrap and supply its own console and worker entry points.
if [[ ${BASH_SOURCE[0]} != "$0" ]]; then return; fi

case "${1:-run}" in
  run)
    require conductor
    require make
    make console-venv
    start_stack
    ;;
  setup)
    setup_workers
    ;;
  register)
    register
    ;;
  *)
    echo "usage: ./run.sh [setup|register|help]" >&2
    exit 2
    ;;
esac
