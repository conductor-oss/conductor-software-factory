#!/usr/bin/env bash
# launch.sh: what start.sh and stop.sh share (the harness's launch contract, docs/APP_LAUNCH.md in the harness).
# Sourced, not run:   . "$(dirname "$0")/scripts/launch.sh"
#
#   launch_env                      read .env (when there is one; the environment wins) and set RUN_DIR and DATA_DIR
#   launch_port NAME DEFAULT [PART] export NAME (a port) unless already set; refuse a port in use, unless PART (the
#                                   part that listens on it) is the one already running
#   launch_part PART URL CMD...     start CMD in the background in its own process group, log to .run/PART.log,
#                                   wait until URL answers (or the part exits), then print `READY PART URL`
#   launch_running PART             true when PART's process is alive
#   launch_stop PART...             stop each part's process group, wait for it to exit, remove its pid file
#   launch_help                     print the variables (.env.example) start.sh reads
set -u

LAUNCH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

launch_env() {
  # .env gives what the environment does not: a port or DATA_DIR passed in (app_starts.py, a person) wins.
  if [ -f "$LAUNCH_ROOT/.env" ]; then
    local line name
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in ''|'#'*) continue ;; esac
      line="${line#export }"; name="${line%%=*}"
      case "$name" in *[!A-Za-z0-9_]*|'') continue ;; esac
      [ -z "${!name+x}" ] && export "$name=$(eval "printf '%s' ${line#*=}")"
    done < "$LAUNCH_ROOT/.env"
  fi
  export RUN_DIR="${RUN_DIR:-$LAUNCH_ROOT/.run}"
  export DATA_DIR="${DATA_DIR:-$RUN_DIR/data}"
  mkdir -p "$RUN_DIR" "$DATA_DIR"
}

launch_help() {
  echo "Usage: ./start.sh   (./stop.sh stops it)"
  echo "Variables (environment or .env; defaults in .env.example):"
  grep -E '^[A-Z][A-Z0-9_]*=' "$LAUNCH_ROOT/.env.example" 2>/dev/null | sed 's/^/  /'
}

_launch_in_use() {   # a port something already listens on
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && { exec 3>&- 3<&-; return 0; }
  return 1
}

launch_port() {
  local name="$1" default="$2" part="${3:-}" value
  value="${!name:-$default}"
  export "$name=$value"
  if [ -n "$part" ] && launch_running "$part"; then return 0; fi   # it is this app's own part, already up
  if _launch_in_use "$value"; then
    echo "port $value ($name) is already in use; set $name to another port (./start.sh --help)" >&2
    return 1
  fi
}

launch_running() {
  local pid
  pid="$(cat "$RUN_DIR/$1.pid" 2>/dev/null)" || return 1
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

_launch_answers() {
  if command -v curl >/dev/null 2>&1; then curl -s -o /dev/null "$1"; return $?; fi
  local hostport="${1#*://}"; hostport="${hostport%%/*}"
  (exec 3<>"/dev/tcp/${hostport%:*}/${hostport##*:}") 2>/dev/null && { exec 3>&- 3<&-; return 0; }
  return 1
}

launch_part() {
  local part="$1" url="$2"; shift 2
  if launch_running "$part"; then
    echo "READY $part $(cat "$RUN_DIR/$part.url" 2>/dev/null || echo "$url") (already running)"; return 0
  fi
  : > "$RUN_DIR/$part.log"
  # A process group of its own (set -m), so stop.sh stops the part and everything it started.
  set -m
  ( cd "$LAUNCH_ROOT" && exec "$@" ) >>"$RUN_DIR/$part.log" 2>&1 &
  local pid=$!
  set +m
  echo "$pid" > "$RUN_DIR/$part.pid"
  # Wait while the part is alive: it is ready when the URL answers, and failed when it exits first.
  until _launch_answers "$url"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "$part did not start; the end of $RUN_DIR/$part.log:" >&2
      tail -n 40 "$RUN_DIR/$part.log" >&2
      rm -f "$RUN_DIR/$part.pid"
      return 1
    fi
    sleep 0.5
  done
  echo "$url" > "$RUN_DIR/$part.url"   # what a second start.sh says, whatever ports it was given
  echo "READY $part $url"
}

launch_stop() {
  local part pid
  for part in "$@"; do
    pid="$(cat "$RUN_DIR/$part.pid" 2>/dev/null)" || continue
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
      while kill -0 "$pid" 2>/dev/null; do sleep 0.2; done
      echo "stopped $part"
    fi
    rm -f "$RUN_DIR/$part.pid" "$RUN_DIR/$part.url"
  done
}
