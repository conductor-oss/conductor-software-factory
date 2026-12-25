# Build: install the exact pins and the app into a virtualenv.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python --no-cache .

# Run: the virtualenv, gunicorn's settings and the workflow definitions, as a user with no privileges.
FROM python:3.12-slim
RUN useradd --system --uid 10001 --no-create-home app && mkdir /data && chown app /data
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY gunicorn.conf.py ./
COPY workflows ./workflows
# SQLite in /data unless DATABASE_URL names a PostgreSQL; gunicorn applies the migrations before it serves.
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 HOST=0.0.0.0 API_PORT=18110 DATA_DIR=/data
USER app
VOLUME /data
EXPOSE 18110
# `app-worker` (the Conductor worker) is a second process: `docker run ... app app-worker`.
CMD ["gunicorn"]
