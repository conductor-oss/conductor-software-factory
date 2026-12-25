#!/bin/sh
# The template's check: CI and the harness run exactly this. Installs the exact pins, lints, checks every workflow
# and tool against the template's rules, runs the tests (no Conductor server needed).
set -eu
cd "$(dirname "$0")/.."
uv sync --quiet --python "${PYTHON_VERSION:-3.12}"
uv run --quiet ruff check .
uv run --quiet python -m harness.validate
uv run --quiet pytest -q
