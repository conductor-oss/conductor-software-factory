#!/bin/sh
# The template's check: CI and the harness run exactly this.
set -eu
cd "$(dirname "$0")/.."
uv sync --quiet
uv run --quiet ruff check .
uv run --quiet mypy src
uv run --quiet pytest -q
