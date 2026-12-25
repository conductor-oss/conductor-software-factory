#!/bin/sh
# The template's check: CI and the harness run exactly this. Install from the lockfile when there is one (exact pins
# otherwise), lint, typecheck, run the unit tests, run the database tests on SQLite (the default) and against a
# throwaway PostgreSQL, build.
set -eu
cd "$(dirname "$0")/.."
if [ -f package-lock.json ]; then
  npm ci --no-audit --no-fund --loglevel=error
else
  npm install --no-audit --no-fund --loglevel=error
fi
npm run lint
npm run typecheck
npm test
env -u DATABASE_URL npm run test:db
sh scripts/with-postgres.sh npm run test:db
npm run build
