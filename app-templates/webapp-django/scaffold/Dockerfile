# Build: install the exact pins into a virtualenv and collect the static files (the theme's CSS among them).
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml README.md ./
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python --no-cache -r pyproject.toml
COPY . .
RUN DJANGO_SETTINGS_MODULE=config.settings.prod DJANGO_SECRET_KEY=build-only DATA_DIR=/tmp/build-data \
    /opt/venv/bin/python manage.py collectstatic --noinput -v 0

# Run: the virtualenv, the code and the collected static files, as a user with no privileges.
FROM python:3.12-slim
RUN useradd --system --uid 10001 --no-create-home app && mkdir /data && chown app /data
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --from=build /app /app
# SQLite in /data unless DATABASE_URL names a PostgreSQL; gunicorn applies the migrations before it serves.
# DJANGO_SECRET_KEY must be given at run time (prod refuses to start without it).
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 DJANGO_SETTINGS_MODULE=config.settings.prod \
    HOST=0.0.0.0 WEB_PORT=18120 DATA_DIR=/data
USER app
VOLUME /data
EXPOSE 18120
# `python manage.py run_worker` (the Conductor worker) is a second process.
CMD ["gunicorn"]
