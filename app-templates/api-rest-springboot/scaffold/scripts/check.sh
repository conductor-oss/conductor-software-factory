#!/bin/sh
# The template's check: CI and the harness run exactly this. Compile, every test and the package. The tests run on
# SQLite (the default database); the repository tests also run against a throwaway PostgreSQL
# (scripts/with-postgres.sh), when PostgreSQL is installed.
set -eu
cd "$(dirname "$0")/.."
if sh scripts/with-postgres.sh true >/dev/null 2>&1; then
  sh scripts/with-postgres.sh mvn -B -q verify
else
  echo "NOT RUN: the PostgreSQL repository tests (PostgreSQL is not installed here); every test on SQLite runs" >&2
  mvn -B -q verify
fi
