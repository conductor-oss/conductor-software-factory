#!/bin/sh
# The template's check: CI and the harness run exactly this. Installs the exact pins, lints, collects the static files
# with the production storage (the tests serve what it collects), then on SQLite (the default): Django's system
# checks, that every model change has its migration, the migrations and the tests; then the migrations and the tests
# again against a throwaway PostgreSQL (scripts/with-postgres.sh).
set -eu
cd "$(dirname "$0")/.."
uv venv --quiet --allow-existing --python "${PYTHON_VERSION:-3.12}" .venv
uv pip install --quiet --python .venv/bin/python -r pyproject.toml --group dev
.venv/bin/ruff check .
.venv/bin/ruff format --check .
data=$(mktemp -d)
trap 'rm -rf "$data"' EXIT
env -u DATABASE_URL DATA_DIR="$data" DJANGO_SETTINGS_MODULE=config.settings.prod DJANGO_SECRET_KEY=check-only \
  .venv/bin/python manage.py collectstatic --noinput --clear -v 0
export DJANGO_SETTINGS_MODULE=config.settings.test
env -u DATABASE_URL DATA_DIR="$data" sh -eu -c '
  .venv/bin/python manage.py check --fail-level WARNING
  .venv/bin/python manage.py makemigrations --check --dry-run
  .venv/bin/python manage.py migrate --noinput -v 0
  .venv/bin/pytest -q
'
sh scripts/with-postgres.sh sh -eu -c '
  .venv/bin/python manage.py migrate --noinput -v 0
  .venv/bin/pytest -q
'
