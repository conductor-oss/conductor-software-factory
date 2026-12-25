#!/bin/sh
# The template's check: CI and the harness run exactly this. Formatting, vet, lint, build, then every test; the store
# tests run on SQLite, and on a throwaway PostgreSQL too (scripts/with-postgres.sh) when PostgreSQL is installed.
set -eu
cd "$(dirname "$0")/.."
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
if sh scripts/with-postgres.sh true >/dev/null 2>&1; then
  sh scripts/with-postgres.sh go test -race -count=1 ./...
else
  echo "NOT RUN: the store tests on PostgreSQL (it is not installed here); they run on SQLite, with every other test" >&2
  go test -race -count=1 ./...
fi
