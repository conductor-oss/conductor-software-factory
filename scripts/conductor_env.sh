#!/usr/bin/env bash
# Shared Conductor environment loading for every shell CLI entrypoint.

# Run deaeb563 inherited a shell without Desktop's CLI. Keep the operator's chosen
# Docker first and use the same fallback for doctor, the console and all workers.
resolve_docker_path() {
  if ! type -P docker >/dev/null && [[ -n ${HOME:-} && -x "$HOME/.docker/bin/docker" ]]; then
    export PATH="${PATH:+$PATH:}$HOME/.docker/bin"
  fi
}

prepare_csf_home() {
  local script selected
  script="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/prepare_home.py" || return
  local interpreter=(python3)
  if ! command -v python3 >/dev/null; then
    interpreter=(uv run --no-project --python 3.13 python)
  fi
  selected=$("${interpreter[@]}" -I "${2:-$script}" "$1" "${3:-private}") || return
  export CSF_HOME="$selected"
}

load_harness_environment() {
  if [[ -z ${CSF_HOME:-} || ${CODING_HARNESS_ENV_LOADED:-} != 1 ]]; then
    prepare_csf_home "$(dirname "$1")" "${2:-}" || return
  fi
  local selected_home="$CSF_HOME" env_file="$CSF_HOME/.env"
  local had_server_url="${CONDUCTOR_SERVER_URL+x}"
  local had_auth_key="${CONDUCTOR_AUTH_KEY+x}"
  local had_auth_secret="${CONDUCTOR_AUTH_SECRET+x}"
  local had_auth_token="${CONDUCTOR_AUTH_TOKEN+x}"
  local had_server_type="${CONDUCTOR_SERVER_TYPE+x}"
  local original_server_url="${CONDUCTOR_SERVER_URL-}"
  local original_auth_key="${CONDUCTOR_AUTH_KEY-}"
  local original_auth_secret="${CONDUCTOR_AUTH_SECRET-}"
  local original_auth_token="${CONDUCTOR_AUTH_TOKEN-}"
  local original_server_type="${CONDUCTOR_SERVER_TYPE-}"
  local missing

  # Treat .env as defaults. Explicit process environment always wins, including an
  # explicitly empty value used to disable a setting from .env.
  if [ -f "$env_file" ] && [ "${CODING_HARNESS_ENV_LOADED:-}" != "1" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$env_file"
    set +a
  fi
  # The location is selected before .env is read and must stay fixed across worker reloads.
  export CSF_HOME="$selected_home"
  [ -z "$had_server_url" ] || export CONDUCTOR_SERVER_URL="$original_server_url"
  [ -z "$had_auth_key" ] || export CONDUCTOR_AUTH_KEY="$original_auth_key"
  [ -z "$had_auth_secret" ] || export CONDUCTOR_AUTH_SECRET="$original_auth_secret"
  [ -z "$had_auth_token" ] || export CONDUCTOR_AUTH_TOKEN="$original_auth_token"
  [ -z "$had_server_type" ] || export CONDUCTOR_SERVER_TYPE="$original_server_type"

  export CONDUCTOR_SERVER_URL="${CONDUCTOR_SERVER_URL:-http://localhost:8080/api}"
  resolve_docker_path
  export CODING_HARNESS_ENV_LOADED=1

  if [ -n "${CONDUCTOR_AUTH_KEY:-}" ] && [ -z "${CONDUCTOR_AUTH_SECRET:-}" ]; then
    missing="CONDUCTOR_AUTH_SECRET"
  elif [ -n "${CONDUCTOR_AUTH_SECRET:-}" ] && [ -z "${CONDUCTOR_AUTH_KEY:-}" ]; then
    missing="CONDUCTOR_AUTH_KEY"
  else
    return 0
  fi
  echo "ERROR: $missing must be set when using Conductor key/secret authentication" >&2
  return 2
}
