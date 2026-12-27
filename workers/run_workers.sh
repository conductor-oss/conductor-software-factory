#!/bin/bash
# Supervised worker poller: restarts on crash with backoff so a transient
# failure (network blip, OOM) doesn't take the harness offline.
#
#   CONDUCTOR_SERVER_URL=http://localhost:8080/api ./run_workers.sh
#
# Split workers across hosts by setting WORKER_MODULES (comma-separated;
# default: every module), e.g.
#   WORKER_MODULES=coding_agent ./run_workers.sh   # heavy: LLM coding sessions
#   WORKER_MODULES=gitops ./run_workers.sh         # light: git + GitHub tasks
set -u
WORKERS_DIR=$(cd "$(dirname "$0")" && pwd)
HARNESS_ROOT=$(cd "$WORKERS_DIR/.." && pwd)
# ``.env`` supplies defaults, but an operator splitting worker roles across
# hosts must be able to override it at the invocation boundary.
WORKER_MODULES_WAS_SET="${WORKER_MODULES+x}"
REQUESTED_WORKER_MODULES="${WORKER_MODULES-}"
requested_domain=${WORKER_DOMAIN-}
# shellcheck disable=SC1091
. "$HARNESS_ROOT/scripts/conductor_env.sh"
# A successor generation (a reload, started by its predecessor with WORKER_HANDOVER_FROM) reads .env again,
# as a fresh start does. It inherited CODING_HARNESS_ENV_LOADED=1, so every reload kept the environment of the
# fleet's first start: ANDROID_SDK_ROOT, added to .env at 15:00, never reached the fleet reloaded at 15:28
# (2026-11-22). The Conductor server and credentials are still the inherited ones (load_harness_environment keeps
# an explicit value), so a reload never moves the fleet to another server.
if [[ -n "${WORKER_HANDOVER_FROM:-}" ]]; then
  unset CODING_HARNESS_ENV_LOADED
fi
load_harness_environment "$HARNESS_ROOT/.env" || exit $?
unset PORT
if [[ "$WORKER_MODULES_WAS_SET" == "x" ]]; then
  export WORKER_MODULES="$REQUESTED_WORKER_MODULES"
fi
cd "$WORKERS_DIR"
PY=.venv/bin/python
if [[ -z "${WORKER_HANDOVER_FROM:-}" ]]; then
  # Print once at launch, before the fleet redirects output to its rolling log.
  banner_color=''
  banner_reset=''
  if [[ -t 1 && -z "${NO_COLOR:-}" && "${TERM:-}" != dumb ]]; then
    banner_color=$'\033[34m'
    banner_reset=$'\033[0m'
  fi
  printf '%s' "$banner_color"
  cat <<'KET'
 |     ________     \
 |    /  _____/      \
 |   /  /             >    Conductor
 |   \  \_____       /     Software Factory
 |    \_______\     /
KET
  printf '%s' "$banner_reset"
fi
if [[ -n "$requested_domain" ]]; then export WORKER_DOMAIN="$requested_domain"; fi
domain=$("$PY" -c 'from common.worker_domain import local; print(local())') || exit 1
if [[ -n "$domain" ]]; then
  echo "[run_workers] Worker: $domain. Open http://localhost:${CSF_CONSOLE_PORT:-8750}/?worker=$domain to select it."
fi
DELAY=5
# The fleet writes its own log, rolled at WORKER_LOG_MAX_MB (1 GB) with WORKER_LOG_KEEP older files, instead of
# whatever the operator redirected it to growing without bound (one such file reached 118 MB in a few days).
# WORKER_LOG_FILE=- keeps the old behaviour: output only on the terminal.
WORKER_LOG_FILE="${WORKER_LOG_FILE:-$CSF_HOME/logs/workers.log}"
if [[ "$WORKER_LOG_FILE" != "-" ]]; then
  # The log writer echoes to a terminal only. Off a terminal it must not keep this script's own stdout: a successor
  # generation's stdout is its predecessor's log pipe, and a writer holding it kept that predecessor's writer from
  # ever reaching end of input, one more leaked writer per reload (44 by 2026-11-22).
  if [[ -t 1 ]]; then log_out=/dev/stdout; else log_out=/dev/null; fi
  # The subshell itself lets go of the inherited descriptors before it becomes the writer (lsof showed the bash
  # subshell holding them beside its Python child).
  exec > >(exec >"$log_out" 2>&1; exec "$PY" "$HARNESS_ROOT/scripts/rolling_log.py" "$WORKER_LOG_FILE" \
              "$(( ${WORKER_LOG_MAX_MB:-1024} * 1024 * 1024 ))" "${WORKER_LOG_KEEP:-3}") 2>&1
  echo "[run_workers] logging to $WORKER_LOG_FILE (rolls at ${WORKER_LOG_MAX_MB:-1024} MB, keeps ${WORKER_LOG_KEEP:-3} older files)"
fi
export PATH="$WORKERS_DIR/.venv/bin:$PATH"
# The service normalizes an unset response timeout to its server default. Keep
# every in-flight task alive with lease extensions so a long, healthy agent or
# verifier is never failed solely for taking time.
export CONDUCTOR_WORKER_ALL_LEASE_EXTEND_ENABLED=true
echo "[run_workers] CONDUCTOR_SERVER_URL=$CONDUCTOR_SERVER_URL modules=${WORKER_MODULES:-<all>}"

# GitHub-backed task modules need a credential, but the supervisor must remain
# available for local-only work when it is absent.  Probe at startup so a
# launchd environment regression is explicit in the worker log instead of
# first surfacing as an opaque failure in a PR task.
case ",${WORKER_MODULES:-gitops}," in
  *,gitops,*|*,swarm,*)
    if gh auth status >/dev/null 2>&1; then
      echo "[run_workers] GitHub authentication preflight passed"
    else
      echo "[run_workers] WARNING: GitHub authentication unavailable; configure gh auth login or GH_TOKEN before running GitHub-backed workflows" >&2
    fi
    ;;
esac
child_pid=""

terminate_descendants() {
  local parent_pid="$1"
  local descendant_pid
  # TaskHandler is a process tree: supervisor -> main -> one poller per task
  # type. ``pkill -P`` only reaches one level, leaving orphan pollers after a
  # reload and recreating the duplicate-poll storm we are trying to prevent.
  for descendant_pid in $(pgrep -P "$parent_pid" 2>/dev/null || true); do
    terminate_descendants "$descendant_pid"
    kill -TERM "$descendant_pid" 2>/dev/null || true
  done
}

terminate_generation() {
  local leader_pid="$1"
  # main.py creates a process group before TaskHandler spawns pollers. Killing
  # that group remains reliable even after main.py exits and its children have
  # already been reparented to PID 1.
  kill -TERM -- "-$leader_pid" 2>/dev/null || true
  terminate_descendants "$leader_pid"
}

stop_poller() {
  if [[ -n "$child_pid" ]]; then
    # Stop the TaskHandler first so its monitor cannot restart a child while
    # the supervisor is shutting down, then terminate every remaining level.
    terminate_generation "$child_pid"
    sleep 0.2
    wait "$child_pid" 2>/dev/null || true
  fi
  exit 0
}

trap stop_poller INT TERM

while true; do
  "$PY" main.py &
  child_pid=$!
  wait "$child_pid"
  code=$?
  # A crashed/reloaded TaskHandler can leave pollers reparented to PID 1. The
  # generation process group gives the supervisor a stable cleanup target.
  terminate_generation "$child_pid"
  child_pid=""
  if [[ "$code" -eq 75 ]]; then
    echo "[run_workers] duplicate worker deployment refused — supervisor exiting"
    exit 0
  fi
  echo "[run_workers] poller exited (code $code) — restarting in ${DELAY}s"
  sleep "$DELAY"
done
