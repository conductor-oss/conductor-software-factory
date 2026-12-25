# Build: install the exact pins into a virtualenv.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml ./
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python --no-cache -r pyproject.toml

# Run: the virtualenv and the harness (workers, workflows, tools, rules, prompts), as a user with no privileges.
# The status endpoint answers on AGENT_PORT with or without a Conductor server; set CONDUCTOR_SERVER_URL to start
# the workers.
FROM python:3.12-slim
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY harness ./harness
COPY workflows ./workflows
COPY tools ./tools
COPY rules ./rules
COPY prompts ./prompts
COPY scripts ./scripts
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 AGENT_HOST=0.0.0.0 AGENT_PORT=18160
USER app
EXPOSE 18160
CMD ["python", "-m", "harness.serve"]
