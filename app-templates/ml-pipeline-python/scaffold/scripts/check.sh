#!/bin/sh
# The template's check: CI and the harness run exactly this. Installs from the pins (from uv.lock once it is
# committed), lints, checks formatting and types, keeps the workflow rules, runs the tests on the fixture data (MLflow
# on a file store and on SQLite), then the store test again against a throwaway PostgreSQL (scripts/with-postgres.sh).
set -eu
cd "$(dirname "$0")/.."
if [ -f uv.lock ]; then uv sync --locked --quiet; else uv sync --quiet; fi
uv run --quiet ruff check .
uv run --quiet ruff format --check .
uv run --quiet mypy
uv run --quiet python -m mlpipeline.validate
uv run --quiet pytest -q
sh scripts/with-postgres.sh uv run --quiet pytest -q tests/test_store.py
