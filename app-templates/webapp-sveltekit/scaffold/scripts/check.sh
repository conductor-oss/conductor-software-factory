#!/bin/sh
# The template's check: CI and the harness run exactly this. Install from the lockfile (or the exact pins in
# package.json before the first lockfile exists), type-check (svelte-check), test, test the store and the
# migrations on SQLite (the default) and on PostgreSQL, build.
set -eu
cd "$(dirname "$0")/.."
if [ -f package-lock.json ]; then
  npm ci --no-audit --no-fund --loglevel=error
else
  npm install --no-audit --no-fund --loglevel=error
fi
npm run check
npm test
env -u DATABASE_URL npm run test:db
sh scripts/with-postgres.sh npm run test:db
npm run build
