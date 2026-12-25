#!/bin/sh
# The template's check: CI and the harness run exactly this.
# The API: compile, every test (on SQLite; the repository tests also against a throwaway PostgreSQL from
# scripts/with-postgres.sh, when PostgreSQL is installed) and the package.
# The front end: install, type-check, tests, and the production build.
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)
if sh scripts/with-postgres.sh true >/dev/null 2>&1; then
  (cd api && sh "$root/scripts/with-postgres.sh" mvn -B -q verify)
else
  echo "NOT RUN: the PostgreSQL repository tests (PostgreSQL is not installed here); every test on SQLite runs" >&2
  (cd api && mvn -B -q verify)
fi
cd web
npm install --no-audit --no-fund --loglevel=error
npm run typecheck
npm test
npm run build
