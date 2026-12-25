# The worker fleet: `python -m mlpipeline.main` polls CONDUCTOR_SERVER_URL for the pipeline's tasks. The same image runs
# the pipeline once without a server (`python -m mlpipeline.run --date 2026-01-15`, on the bundled fixture) and the
# status page (`python -m mlpipeline.status`, port 18150). MLflow keeps its runs in SQLite under /data unless
# DATABASE_URL (PostgreSQL) or MLFLOW_TRACKING_URI (an MLflow server) names another store.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-install-project
COPY src ./src
COPY configs ./configs
COPY workflows ./workflows
COPY tests/fixtures ./tests/fixtures
RUN uv sync --no-dev

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 ml && mkdir -p /data && chown ml /data
WORKDIR /app
COPY --from=build --chown=ml /app /app
# MLflow checks ./mlruns even when artifacts live under /data. Compose can run with the host UID, not ml.
RUN mkdir -p /app/mlruns && chown ml /app /app/mlruns
ENV PATH=/app/.venv/bin:$PATH DATA_DIR=/data STATUS_HOST=0.0.0.0 STATUS_PORT=18150
USER ml
EXPOSE 18150
CMD ["python", "-m", "mlpipeline.main"]
