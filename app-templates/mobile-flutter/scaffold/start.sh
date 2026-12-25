#!/usr/bin/env bash
# Builds the app for the web (once, and again when lib/, web/ or pubspec.yaml changed) and serves the build in the
# background on WEB_PORT, printing `READY web <url>`; ./stop.sh stops it. The phone builds are `flutter run` on a
# device or simulator (README.md). API_BASE_URL is compiled in with --dart-define.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if launch_running web; then echo "READY web http://127.0.0.1:${WEB_PORT:-18150}/ (already running; ./stop.sh stops it)"; exit 0; fi
command -v flutter >/dev/null 2>&1 || { echo "Flutter (stable, 3.47 or later) is needed: https://docs.flutter.dev/get-started/install" >&2; exit 1; }
launch_port WEB_PORT 18150
API_BASE_URL="${API_BASE_URL:-http://localhost:18100}"
stamp="build/web/.api-base-url"
if [ ! -f build/web/index.html ] || [ "$(cat "$stamp" 2>/dev/null)" != "$API_BASE_URL" ] \
   || [ -n "$(find lib web pubspec.yaml -type f -newer build/web/index.html 2>/dev/null | head -n 1)" ]; then
  flutter build web --release --dart-define=API_BASE_URL="$API_BASE_URL"
  printf '%s' "$API_BASE_URL" > "$stamp"
fi
launch_part web "http://127.0.0.1:$WEB_PORT/" dart run tool/serve_web.dart
