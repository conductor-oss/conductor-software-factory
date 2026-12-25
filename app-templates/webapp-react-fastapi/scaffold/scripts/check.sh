#!/bin/sh
# The template's check: CI and the harness run exactly this.
# The API: installs the exact pins, lints (ruff), type-checks (mypy, strict), runs every test on SQLite, runs the
# repository tests again on a throwaway PostgreSQL (scripts/with-postgres.sh) and builds the wheel.
# The front end: installs from the lockfile, type-checks and builds (tsc, vite), runs its tests (vitest).
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)
cd "$root/api"
uv venv --quiet --allow-existing --python "${PYTHON_VERSION:-3.12}" .venv
uv pip install --quiet --python .venv/bin/python -e . --group dev
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy
env -u DATABASE_URL .venv/bin/pytest -q
sh "$root/scripts/with-postgres.sh" .venv/bin/pytest -q tests/test_notes_repository.py
uv build --quiet --wheel --out-dir dist
cd "$root/web"
npm ci --no-audit --no-fund --loglevel=error
npm run build
npm test
