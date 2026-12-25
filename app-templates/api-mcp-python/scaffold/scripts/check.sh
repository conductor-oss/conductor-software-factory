#!/bin/sh
# The template's check: CI and the harness run exactly this. Installs the exact pins, lints, runs the tests (the
# tools, the tool list, and the server over streamable HTTP).
set -eu
cd "$(dirname "$0")/.."
uv sync --quiet --python "${PYTHON_VERSION:-3.12}"
uv run --quiet ruff check .
uv run --quiet ruff format --check .
uv run --quiet pytest -q
