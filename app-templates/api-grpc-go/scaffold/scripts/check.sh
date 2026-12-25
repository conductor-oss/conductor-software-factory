#!/bin/sh
# The template's check: CI and the harness run exactly this. It regenerates gen/ from proto/ (make proto, pinned
# plugins) where protoc is installed, then checks formatting, vets and runs every test under the race detector. The
# store tests run on SQLite, and on a throwaway PostgreSQL too (scripts/with-postgres.sh) when PostgreSQL is installed.
set -eu
cd "$(dirname "$0")/.."
if command -v protoc >/dev/null 2>&1; then
  target=check
else
  echo "NOT RUN: make proto (protoc is not installed here); gen/ is checked as committed" >&2
  target=check-code
fi
if sh scripts/with-postgres.sh true >/dev/null 2>&1; then
  sh scripts/with-postgres.sh make "$target"
else
  echo "NOT RUN: the store tests on PostgreSQL (it is not installed here); they run on SQLite, with every other test" >&2
  make "$target"
fi
