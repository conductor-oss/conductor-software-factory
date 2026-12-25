# Build: install the exact pins and the app into a virtualenv.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python --no-cache .

# Run: the virtualenv and the workflow definitions, as a user with no privileges. With no DATABASE_URL the data is
# SQLite in /data (mount a volume there to keep it); docker-compose or `-e DATABASE_URL=postgres://...` for PostgreSQL.
FROM python:3.12-slim
RUN useradd --system --uid 10001 --no-create-home app && mkdir /data && chown app /data
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY workflows ./workflows
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 HOST=0.0.0.0 API_PORT=18100 DATA_DIR=/data
USER app
VOLUME /data
EXPOSE 18100
# `app` applies the migrations not applied yet, then serves; `app-worker` is a second process.
CMD ["app"]
