#!/bin/sh
# The template's check: CI and the harness run exactly this.
# The API (api/): gofmt, go vet, golangci-lint, build, every test; the store tests run on SQLite, and on a throwaway
# PostgreSQL too (scripts/with-postgres.sh) when PostgreSQL is installed.
# The web front end (web/): install from the lockfile, type-check, test, build.
set -eu
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/api"
unformatted=$(gofmt -l .)
if [ -n "$unformatted" ]; then
  echo "not gofmt-formatted:" >&2
  echo "$unformatted" >&2
  exit 1
fi
go vet ./...
if command -v golangci-lint >/dev/null 2>&1; then
  golangci-lint run ./...
else
  echo "NOT RUN: golangci-lint is not installed here (CI installs v2.5.0); gofmt and go vet ran" >&2
fi
go build ./...
if sh "$root/scripts/with-postgres.sh" true >/dev/null 2>&1; then
  sh "$root/scripts/with-postgres.sh" go test -race -count=1 ./...
else
  echo "NOT RUN: the store tests on PostgreSQL (it is not installed here); they run on SQLite, with every other test" >&2
  go test -race -count=1 ./...
fi
cd "$root/web"
npm ci --no-audit --no-fund
npm run typecheck
npm test
npm run build
