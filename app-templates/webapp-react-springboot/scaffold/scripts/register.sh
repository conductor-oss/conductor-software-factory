#!/bin/sh
# Registers every task definition and workflow on CONDUCTOR_SERVER_URL (version 1, replaced in place).
set -eu
cd "$(dirname "$0")/.."
: "${CONDUCTOR_SERVER_URL:?set CONDUCTOR_SERVER_URL, e.g. http://localhost:8080/api}"
tasks=$(printf '['; first=1; for f in workflows/tasks/*.json; do [ $first = 1 ] || printf ','; cat "$f"; first=0; done; printf ']')
curl -fsS -X POST -H 'Content-Type: application/json' "$CONDUCTOR_SERVER_URL/metadata/taskdefs" --data "$tasks" >/dev/null
for f in workflows/*.json; do
  curl -fsS -X PUT -H 'Content-Type: application/json' "$CONDUCTOR_SERVER_URL/metadata/workflow" --data "[$(cat "$f")]" >/dev/null
  echo "registered $f"
done
