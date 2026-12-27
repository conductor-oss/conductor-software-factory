auth_name() { printf 'factory-dex-%s' "$(printf %s "$LAUNCH_ROOT" | openssl dgst -sha256 | awk '{print substr($NF,1,18)}')"; }

auth_stop() {
  if [ -f "$RUN_DIR/dex.id" ]; then
    local id; id=$(cat "$RUN_DIR/dex.id")
    if docker inspect "$id" >/dev/null 2>&1; then docker rm -f "$id" >/dev/null; fi
    rm -f "$RUN_DIR/dex.id"
  fi
}

auth_start() {
  export AUTH_DB="${AUTH_DB:-$DATA_DIR/auth.db}"
  case "${AUTH_MODE:-${DJANGO_SETTINGS_MODULE:-local}}" in
    oidc|auth0|config.settings.prod)
      : "${OIDC_ISSUER:?set OIDC_ISSUER}" "${OIDC_CLIENT_ID:?set OIDC_CLIENT_ID}" "${OIDC_CLIENT_SECRET:?set OIDC_CLIENT_SECRET}" "${OIDC_REDIRECT_URI:?set OIDC_REDIRECT_URI}"
      export DJANGO_SETTINGS_MODULE=config.settings.prod; return ;;
    local|config.settings.dev) ;;
    *) echo 'AUTH_MODE must be local, auth0 or oidc' >&2; return 1 ;;
  esac
  [ "${DJANGO_SETTINGS_MODULE:-}" != config.settings.prod ] && [ "${HOST:-127.0.0.1}" = 127.0.0.1 ] || { echo 'Local Dex is for loopback development only' >&2; return 1; }
  local folder="$RUN_DIR/dex" name; name=$(auth_name)
  . scripts/dex-user.sh
  dex_user "$name"
  mkdir -p "$folder"; chmod 700 "$folder"
  export DEX_PORT="${DEX_PORT:-18956}" WEB_PORT="${WEB_PORT:-18120}"
  for port in "$DEX_PORT" "$WEB_PORT"; do [[ "$port" =~ ^[0-9]+$ ]] && (( port > 0 && port < 65536 )) || return 1; done
  if [ ! -s "$folder/cert.pem" ]; then
    (umask 077; openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj '/CN=localhost' -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' -keyout "$folder/key.pem" -out "$folder/cert.pem" 2>/dev/null)
  fi
  [ -s "$folder/secret" ] || (umask 077; openssl rand -hex 32 > "$folder/secret")
  export OIDC_ISSUER="https://localhost:$DEX_PORT" OIDC_CLIENT_ID=factory-local OIDC_CLIENT_SECRET="$(cat "$folder/secret")"
  export OIDC_REDIRECT_URI="https://localhost:$WEB_PORT/auth/callback" AUTH_READY_URL="https://localhost:$WEB_PORT/auth/welcome"
  local ca="${SSL_CERT_FILE:-}"
  if [ -z "$ca" ]; then
    for ca in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem; do [ ! -r "$ca" ] || break; done
  fi
  cat "$ca" "$folder/cert.pem" > "$folder/trust.pem"
  export SSL_CERT_FILE="$folder/trust.pem" CURL_CA_BUNDLE="$folder/trust.pem"
  export GUNICORN_CMD_ARGS="--certfile '$folder/cert.pem' --keyfile '$folder/key.pem'"
  (umask 077; cat > "$folder/config.yaml.next" <<EOF
issuer: $OIDC_ISSUER
storage: {type: memory}
web: {https: '0.0.0.0:5556', tlsCert: /factory/cert.pem, tlsKey: /factory/key.pem}
oauth2: {skipApprovalScreen: true}
staticClients:
- id: factory-local
  name: Local factory app
  secret: '$OIDC_CLIENT_SECRET'
  redirectURIs: ['$OIDC_REDIRECT_URI']
enablePasswordDB: true
staticPasswords:
- email: developer@example.test
  username: developer
  userID: "00000000-0000-4000-8000-000000000001"
  hash: '$DEX_PASSWORD_HASH'
EOF
  )
  if ! cmp -s "$folder/config.yaml.next" "$folder/config.yaml"; then auth_stop; mv "$folder/config.yaml.next" "$folder/config.yaml"; else rm "$folder/config.yaml.next"; fi
  if [ ! -s "$RUN_DIR/dex.id" ] || [ "$(docker inspect -f '{{.State.Running}}' "$(cat "$RUN_DIR/dex.id")" 2>/dev/null || :)" != true ]; then
    auth_stop
    docker run -d --name "$name" --user "$(id -u):$(id -g)" -p "127.0.0.1:$DEX_PORT:5556" -v "$folder:/factory:ro" ghcr.io/dexidp/dex:v2.44.0 dex serve /factory/config.yaml > "$RUN_DIR/dex.id"
  fi
  deadline=$(( $(date +%s) + 300 )); progress=$(( $(date +%s) + 10 ))
  until curl --max-time 2 --silent --fail "$OIDC_ISSUER/.well-known/openid-configuration" >/dev/null; do
    now=$(date +%s)
    if [ "$now" -ge "$deadline" ]; then echo "service startup deadline exceeded" >&2; exit 1; fi
    if [ "$now" -ge "$progress" ]; then echo "waiting for service readiness" >&2; progress=$((now + 10)); fi
    [ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ] || { echo 'Local Dex did not start' >&2; return 1; }; sleep 0.2
  done
  printf 'Local login: https://localhost:%s/auth/login\n' "$WEB_PORT"
}
