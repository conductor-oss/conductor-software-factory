#!/bin/sh
# Starts the agent on a goal: scripts/run.sh "What time is it in Tokyo?" [mcpServer]
set -eu
: "${CONDUCTOR_SERVER_URL:?set CONDUCTOR_SERVER_URL}"
goal=${1:?a goal}
mcp=${2:-}
body=$(GOAL="$goal" MCP="$mcp" python3 -c 'import json,os; print(json.dumps({"goal": os.environ["GOAL"], "mcpServer": os.environ["MCP"]}))')
curl -fsS -X POST -H 'Content-Type: application/json' "$CONDUCTOR_SERVER_URL/workflow/agent_harness" --data "$body"
echo
