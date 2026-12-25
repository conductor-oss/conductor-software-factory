#!/usr/bin/env bash
# Starts the app in the background: the Spring Boot API (api/, on SQLite in $DATA_DIR/app.db, created and migrated on
# first start) and the React front end (web/, Vite's dev server, which proxies /api to the API). Prints
# `READY <part> <url>` for each once it answers. ./stop.sh stops both; ./start.sh --help lists the variables.
# DATABASE_URL (postgres://...) switches the API to PostgreSQL. DB_PORT is only docker compose's host port for it.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
JAR=api/target/app-0.1.0.jar

if launch_running api; then
  export API_PORT="$(cat "$RUN_DIR/api.port")"
  echo "READY api http://127.0.0.1:$API_PORT/actuator/health/readiness (already running)"
else
  launch_port API_PORT 18201
  # Build the jar the first time, and again whenever a source is newer than it.
  if [ ! -f "$JAR" ] || [ -n "$(find api/pom.xml api/src -type f -newer "$JAR" -print -quit)" ]; then
    echo "building $JAR (mvn package)"
    mvn -B -q -f api/pom.xml -DskipTests package
  fi
  echo "$API_PORT" > "$RUN_DIR/api.port"
  launch_part api "http://127.0.0.1:$API_PORT/actuator/health/readiness" java -jar "$JAR"
fi

if launch_running web; then
  echo "READY web http://127.0.0.1:$(cat "$RUN_DIR/web.port")/ (already running)"
else
  launch_port WEB_PORT 18200
  # Install the front end's dependencies the first time, and again when package.json changed since.
  if [ ! -d web/node_modules ] || [ web/package.json -nt web/node_modules/.package-lock.json ]; then
    echo "installing web/ dependencies (npm install)"
    (cd web && npm install --no-audit --no-fund --loglevel=error)
  fi
  echo "$WEB_PORT" > "$RUN_DIR/web.port"
  # vite.config.ts reads WEB_PORT and API_PORT (exported above).
  launch_part web "http://127.0.0.1:$WEB_PORT/" bash -c 'cd web && exec ./node_modules/.bin/vite'
fi
