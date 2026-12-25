# The worker fleet: `python -m pipeline.main` polls CONDUCTOR_SERVER_URL for the pipeline's tasks. The same image runs
# the pipeline once without a server (`python -m pipeline.run --date 2026-01-15`, on the bundled sample) and the status
# page (`python -m pipeline.status`, port 18140).
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-install-project
COPY src ./src
COPY workflows ./workflows
COPY sample ./sample
RUN uv sync --no-dev

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 pipeline && mkdir -p /data && chown pipeline /data
WORKDIR /app
COPY --from=build --chown=pipeline /app /app
ENV PATH=/app/.venv/bin:$PATH DATA_DIR=/data PIPELINE_SOURCE_DIR=/app/sample STATUS_HOST=0.0.0.0 STATUS_PORT=18140
USER pipeline
EXPOSE 18140
CMD ["python", "-m", "pipeline.main"]
