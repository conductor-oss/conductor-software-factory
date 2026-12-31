#!/bin/sh
# Registers every task definition and workflow on CONDUCTOR_SERVER_URL (version 1, replaced in place).
set -eu
cd "$(dirname "$0")/.."
: "${CONDUCTOR_SERVER_URL:?set CONDUCTOR_SERVER_URL, e.g. http://localhost:8080/api}"
# A clean checkout has no tasks directory after the last definition is removed.
for dir in workflows workflows/tasks; do
  if [ -e "$dir" ] && ! { [ -d "$dir" ] && [ -r "$dir" ] && [ -x "$dir" ]; }; then
    echo "Cannot read definition directory $dir" >&2
    exit 1
  fi
done
tasks=''
for f in workflows/tasks/*.json; do
  [ -e "$f" ] || continue
  definition=$(cat "$f")
  [ -n "$definition" ] || { echo "Empty definition $f" >&2; exit 1; }
  tasks="${tasks:+$tasks,}$definition"
done
if [ -n "$tasks" ]; then
  curl -fsS -X POST -H 'Content-Type: application/json' "$CONDUCTOR_SERVER_URL/metadata/taskdefs" --data "[$tasks]" >/dev/null
fi
for f in workflows/*.json; do
  [ -e "$f" ] || continue
  definition=$(cat "$f")
  [ -n "$definition" ] || { echo "Empty definition $f" >&2; exit 1; }
  curl -fsS -X PUT -H 'Content-Type: application/json' "$CONDUCTOR_SERVER_URL/metadata/workflow" --data "[$definition]" >/dev/null
  echo "registered $f"
done
