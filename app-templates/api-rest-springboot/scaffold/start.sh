#!/usr/bin/env bash
# Starts the service in the background on SQLite ($DATA_DIR/app.db, created and migrated on first start) and prints
# `READY api <url>` once it answers. ./stop.sh stops it; ./start.sh --help lists the variables it reads.
# DATABASE_URL (postgres://...) switches it to PostgreSQL. DB_PORT is only docker compose's host port for PostgreSQL.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
JAR=target/app-0.1.0.jar
if launch_running api; then
  echo "READY api http://127.0.0.1:$(cat "$RUN_DIR/api.port" 2>/dev/null || echo "${API_PORT:-18180}")/actuator/health/readiness (already running)"
  exit 0
fi
launch_port API_PORT 18180
# Build the jar the first time, and again whenever a source is newer than it.
if [ ! -f "$JAR" ] || [ -n "$(find pom.xml src -type f -newer "$JAR" -print -quit)" ]; then
  echo "building $JAR (mvn package)"
  mvn -B -q -DskipTests package
fi
echo "$API_PORT" > "$RUN_DIR/api.port"
launch_part api "http://127.0.0.1:$API_PORT/actuator/health/readiness" java -jar "$JAR"
