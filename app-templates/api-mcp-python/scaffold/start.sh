#!/usr/bin/env bash
# Starts the MCP server over streamable HTTP in the background and waits until it answers (./stop.sh stops it).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
if ! launch_running mcp; then
  if [ ! -x .venv/bin/app ]; then
    echo "installing (first start): uv sync"
    uv sync --quiet --python "${PYTHON_VERSION:-3.12}"
  fi
  launch_port MCP_PORT 18130
fi
export MCP_PORT="${MCP_PORT:-18130}" MCP_HOST="${MCP_HOST:-127.0.0.1}"
launch_part mcp "http://127.0.0.1:$MCP_PORT/healthz" .venv/bin/app --http
echo "MCP endpoint: http://127.0.0.1:$MCP_PORT/mcp (streamable HTTP, stateless)"
