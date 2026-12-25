#!/usr/bin/env bash
# Serves the site in the background and prints `READY web <url>` once it answers (./stop.sh stops it).
# The first run installs the dependencies. The port is WEB_PORT (default 18170); `./start.sh --help` lists it.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
launch_running web && { echo "READY web http://127.0.0.1:${WEB_PORT:-18170}/ (already running)"; exit 0; }
launch_port WEB_PORT 18170
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
# Vite's dev server: every page as it is now, no build to go stale (the Dockerfile serves the built site).
launch_part web "http://127.0.0.1:$WEB_PORT/" node_modules/.bin/vite --port "$WEB_PORT" --strictPort --host 127.0.0.1
