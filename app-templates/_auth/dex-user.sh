# Keep the local password out of the project, Docker build context and logs.
dex_user() {
  local dir="${XDG_STATE_HOME:-$HOME/.local/state}/$1" record
  (umask 077
    mkdir -p "$dir"
    chmod 700 "$dir"
    if [ ! -s "$dir/dex-password" ]; then
      openssl rand -hex 20 > "$dir/dex-password"
      rm -f "$dir/dex-hash"
    fi
    # Reuse the salted hash so a second start leaves a running Dex alone.
    if [ ! -s "$dir/dex-hash" ] || [ "$dir/dex-password" -nt "$dir/dex-hash" ]; then
      if command -v htpasswd >/dev/null; then
        record=$(htpasswd -niBC 10 developer < "$dir/dex-password")
      else
        record=$(docker run --rm -i httpd:2.4-alpine htpasswd -niBC 10 developer < "$dir/dex-password")
      fi
      [[ $record == 'developer:$2'* ]] || { echo 'Could not hash the local Dex password' >&2; exit 1; }
      printf '%s\n' "${record#*:}" > "$dir/dex-hash"
    fi
  )
  DEX_PASSWORD_HASH=$(cat "$dir/dex-hash")
  export DEX_PASSWORD_HASH
  printf 'Dex sign-in: developer@example.test (password file: %s/dex-password)\n' "$dir"
}
