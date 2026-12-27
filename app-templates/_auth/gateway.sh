gateway_project="factory-$(pwd -P | shasum -a 256 | cut -c1-16)"
gateway_start() {
  local part="$1" port="$2" files=(-f docker-compose.yml)
  export APP_UID="$(id -u)" APP_GID="$(id -g)"
  case "${AUTH_MODE:-local}" in
    local)
      if [[ -n ${OIDC_ISSUER:-}${APP_ORIGIN:-}${OIDC_CLIENT_ID:-}${OIDC_CLIENT_SECRET:-} ]]; then
        echo 'Set AUTH_MODE=auth0 or AUTH_MODE=oidc to use configured credentials; refusing to start the local issuer.' >&2; return 1
      fi
      [[ $port =~ ^[0-9]+$ && $DEX_PORT =~ ^[0-9]+$ && $port != "$DEX_PORT" ]] || return 1
      export APP_ORIGIN="http://localhost:$port" OIDC_ISSUER="http://localhost:$DEX_PORT/dex" OIDC_CLIENT_ID=factory-local
      . scripts/dex-user.sh
      dex_user "$gateway_project"
      export AUTH_COOKIE_NAME="_factory_dex_${gateway_project#factory-}"
      local keydir="${XDG_STATE_HOME:-$HOME/.local/state}/$gateway_project"
      (umask 077; mkdir -p "$keydir"; for key in cookie client; do [ -s "$keydir/$key" ] || openssl rand -base64 32 > "$keydir/$key"; done)
      export OIDC_CLIENT_SECRET="$(cat "$keydir/client")" AUTH_COOKIE_SECRET="$(tr '/+' '_-' < "$keydir/cookie")"
      files+=(-f compose.dex.yml);;
    auth0|oidc)
      [[ ${APP_ORIGIN:-} =~ ^https://[^/?#]+$ && ${OIDC_ISSUER:-} == https://* ]] || { echo 'Set an HTTPS APP_ORIGIN (no path) and OIDC_ISSUER; see auth_config.md' >&2; return 1; }
      : "${OIDC_CLIENT_ID:?}" "${OIDC_CLIENT_SECRET:?}" "${AUTH_COOKIE_SECRET:?}";;
    *) echo 'AUTH_MODE must be local, auth0 or oidc' >&2; return 1;;
  esac
  if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
    case "$part" in
      status) sh scripts/register.sh; files+=(--profile worker);;
      agent) sh scripts/register.sh;;
    esac
  fi
  docker compose -p "$gateway_project" "${files[@]}" up -d --wait --wait-timeout 300 --build --remove-orphans
  local container probe=curlimages/curl:8.17.0
  container=$(docker compose -p "$gateway_project" "${files[@]}" ps -q "$part")
  docker image inspect "$probe" >/dev/null 2>&1 || docker pull "$probe"
  deadline=$(( $(date +%s) + 300 )); progress=$(( $(date +%s) + 10 ))
  until docker run --rm --network "container:$container" "$probe" --max-time 2 -fsS -o /dev/null "http://127.0.0.1:$4$3"; do
    now=$(date +%s)
    if [ "$now" -ge "$deadline" ]; then echo "service startup deadline exceeded" >&2; exit 1; fi
    if [ "$now" -ge "$progress" ]; then echo "waiting for service readiness" >&2; progress=$((now + 10)); fi
    [ "$(docker inspect -f '{{.State.Running}}' "$container")" = true ] || { echo "$part stopped before it was ready" >&2; return 1; }
    sleep 0.5
  done
  deadline=$(( $(date +%s) + 300 )); progress=$(( $(date +%s) + 10 ))
  until curl --max-time 2 -fsS "http://127.0.0.1:$port/ping" >/dev/null 2>&1; do
    now=$(date +%s)
    if [ "$now" -ge "$deadline" ]; then echo "service startup deadline exceeded" >&2; exit 1; fi
    if [ "$now" -ge "$progress" ]; then echo "waiting for service readiness" >&2; progress=$((now + 10)); fi
    [ -n "$(docker compose -p "$gateway_project" "${files[@]}" ps --status running -q login)" ] || return 1
    sleep 0.2
  done
  printf 'READY %s %s%s\n' "$part" "$APP_ORIGIN" "$3"
}

gateway_stop() {
  APP_ORIGIN=https://unused.invalid OIDC_ISSUER=https://unused.invalid OIDC_CLIENT_ID=unused OIDC_CLIENT_SECRET=unused AUTH_COOKIE_SECRET=unused \
    docker compose -p "$gateway_project" -f docker-compose.yml -f compose.dex.yml --profile '*' down --remove-orphans
}
