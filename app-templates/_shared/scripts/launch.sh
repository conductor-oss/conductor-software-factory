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
  # A second start (and stop) must use the actual ports of the first start.
  if [ -f "$RUN_DIR/ports" ]; then
    while IFS='=' read -r name value; do
      if [[ $name =~ ^[A-Z_][A-Z0-9_]*_PORT$ && $value =~ ^[0-9]+$ ]]; then
        [ -n "${!name:-}" ] || export "$name=$value"
      fi
    done < "$RUN_DIR/ports"
  fi
  if [ "${0##*/}" = start.sh ]; then
    local picked
    rm -f "$RUN_DIR/retry"
    picked=$(python3 "$LAUNCH_ROOT/scripts/csf-port" defaults)
    if [ -n "$picked" ]; then
      printf '%s\n' "$picked" >> "$RUN_DIR/ports"
      while IFS= read -r line; do export "$line"; done <<< "$picked"
    fi
    if [ -z "${CSF_LAUNCH_ID:-}" ]; then trap '_launch_retry "$?"' EXIT; fi
  elif [ "${0##*/}" = stop.sh ]; then
    rm -f "$RUN_DIR/ports"
  fi
}

_launch_retry() {
  local status=$1
  [ "$status" -ne 0 ] && [ -s "$RUN_DIR/ports" ] || return "$status"
  [ -f "$RUN_DIR/retry" ] && [ "${CSF_START_ATTEMPT:-1}" -lt 3 ] || return "$status"
  rm -f "$RUN_DIR/retry"
  while IFS='=' read -r name _; do
    if [[ $name =~ ^[A-Z_][A-Z0-9_]*_PORT$ ]]; then unset "$name"; fi
  done < "$RUN_DIR/ports"
  "$LAUNCH_ROOT/stop.sh" || return "$status"
  export CSF_START_ATTEMPT=$(( ${CSF_START_ATTEMPT:-1} + 1 ))
  exec "$LAUNCH_ROOT/start.sh"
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
  # Callers may omit PART. Only reuse a recorded URL when the original process
  # generation still owns the socket and the service answers.
  local record saved candidate
  for record in "$RUN_DIR"/*.url; do
    [ -s "$record" ] || continue
    candidate="${record##*/}"; candidate="${candidate%.url}"
    [ -z "$part" ] || [ "$candidate" = "$part" ] || continue
    saved=$(cat "$record")
    if [[ "$saved/" == *":$value/"* ]] && launch_running "$candidate" &&
       _launch_owned "$saved" "$(cat "$RUN_DIR/$candidate.pid")" && _launch_answers "$saved"; then
      return 0
    fi
  done
  if _launch_in_use "$value"; then
    touch "$RUN_DIR/retry"
    echo "port $value ($name) is already in use; set $name to another port (./start.sh --help)" >&2
    return 1
  fi
}

launch_running() {
  local pid
  pid="$(cat "$RUN_DIR/$1.pid" 2>/dev/null)" || return 1
  [[ "$pid" =~ ^[1-9][0-9]+$ ]] && kill -0 "$pid" 2>/dev/null &&
    [ "$(ps -p "$pid" -o lstart=)" = "$(cat "$RUN_DIR/$1.birth" 2>/dev/null)" ]
}

_launch_answers() {
  local status
  status=$(curl -s --max-time 2 --noproxy '*' -o /dev/null -w '%{http_code}' "$1") || return 1
  [[ $status =~ ^[234][0-9][0-9]$ ]]
}

_launch_owned() {
  local port="${1#*://}" pid="$2" owner found=1
  port="${port%%/*}"; port="${port##*:}"
  for owner in $(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null); do
    [ "$(ps -p "$owner" -o pgid= | tr -d ' ')" = "$pid" ] || return 1
    found=0
  done
  return "$found"
}

launch_reuse() {
  local part="$1" url pid
  launch_running "$part" || return 1
  url=$(cat "$RUN_DIR/$part.url" 2>/dev/null || :)
  pid=$(cat "$RUN_DIR/$part.pid")
  if [ -n "$url" ] && _launch_owned "$url" "$pid" && _launch_answers "$url" && _launch_owned "$url" "$pid"; then
    echo "READY $part $url (already running)"
    return 0
  fi
  # A surviving wrapper can have lost its listener. Only stop the recorded generation.
  launch_stop "$part"
  return 1
}

launch_part() {
  local part="$1" url="$2"; shift 2
  launch_reuse "$part" && return 0
  : > "$RUN_DIR/$part.log"
  # A process group of its own (set -m), so stop.sh stops the part and everything it started.
  set -m
  ( cd "$LAUNCH_ROOT" && exec "$@" ) >>"$RUN_DIR/$part.log" 2>&1 &
  local pid=$!
  set +m
  echo "$pid" > "$RUN_DIR/$part.pid"
  ps -p "$pid" -o lstart= > "$RUN_DIR/$part.birth" || :
  local deadline=$((SECONDS + 120)) progress=$((SECONDS + 10))
  # Wait while the part is alive: it is ready when the URL answers, and failed when it exits first.
  until _launch_owned "$url" "$pid" && _launch_answers "$url"; do
    if grep -Eiq 'EADDRINUSE|address already in use' "$RUN_DIR/$part.log" || (( SECONDS >= deadline )); then
      echo "$part startup failed on $url" >&2
      tail -n 10 "$RUN_DIR/$part.log" >&2
      touch "$RUN_DIR/retry"
      launch_stop "$part"
      return 1
    fi
    if (( SECONDS >= progress )); then
      echo "waiting for $part on $url, PID $pid, log bytes $(wc -c < "$RUN_DIR/$part.log")"
      progress=$((SECONDS + 10))
    fi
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
    if launch_running "$part"; then
      kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
      local deadline=$((SECONDS + 10))
      while launch_running "$part"; do
        if (( SECONDS >= deadline )); then kill -KILL -- "-$pid" 2>/dev/null || :; break; fi
        sleep 0.2
      done
      echo "stopped $part"
    fi
    rm -f "$RUN_DIR/$part.pid" "$RUN_DIR/$part.url" "$RUN_DIR/$part.birth"
  done
}
