#!/bin/sh
# The template's check: CI and the harness run exactly this. Installs the exact pins, lints, type-checks, runs every
# test on SQLite (the default), runs the repository tests again against a throwaway PostgreSQL
# (scripts/with-postgres.sh) and builds the wheel.
set -eu
cd "$(dirname "$0")/.."
uv venv --quiet --allow-existing --python "${PYTHON_VERSION:-3.12}" .venv
uv pip install --quiet --python .venv/bin/python -e . --group dev
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy
env -u DATABASE_URL .venv/bin/pytest -q
sh scripts/with-postgres.sh .venv/bin/pytest -q tests/test_notes_repository.py
uv build --quiet --wheel --out-dir dist
