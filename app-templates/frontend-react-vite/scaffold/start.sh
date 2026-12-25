#!/usr/bin/env bash
# Starts the front end in the background: Vite's dev server on WEB_PORT (default 18160). It holds no server or
# database server of its own: without VITE_API_BASE_URL, notes are saved in this browser. Its log and
# process id are in .run/. ./stop.sh stops it; ./start.sh --help lists the variables.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
# Already running, it keeps its port (launch_part then says so); a new start refuses a port in use.
if launch_running web; then export WEB_PORT="${WEB_PORT:-18160}"; else launch_port WEB_PORT 18160; fi
# Installs what is missing the first time.
[ -d node_modules ] || npm install --no-audit --no-fund --loglevel=error
launch_part web "http://127.0.0.1:$WEB_PORT/" node_modules/.bin/vite --port "$WEB_PORT" --strictPort --host 127.0.0.1
