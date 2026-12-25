#!/bin/sh
# The template's check: CI and the harness run exactly this. Install, build (type-checks both workspaces), test on
# SQLite, then the database test again on a throwaway PostgreSQL (scripts/with-postgres.sh, never port 5432).
set -eu
cd "$(dirname "$0")/.."
if [ -f package-lock.json ]; then
  npm ci --no-audit --no-fund --loglevel=error
else
  npm install --no-audit --no-fund --loglevel=error
fi
npm run build
npm test
sh scripts/with-postgres.sh npm run test:db
