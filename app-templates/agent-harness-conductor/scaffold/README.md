# Agent harness

An agent built as Conductor workflows. `workflows/agent_harness.json` is the loop:

1. **Discover**: the MCP server's tools (`LIST_MCP_TOOLS`), when `mcpServer` is given, beside the tools in
   `tools/registry.json`.
2. **Think**: `LLM_CHAT_COMPLETE` with the conversation and the tools.
3. **Act**: every tool call the model made runs side by side in a `FORK_JOIN_DYNAMIC`: a worker tool as its task,
   an MCP tool as `CALL_MCP_TOOL`, an http tool as an `HTTP` task.
4. **Observe**: the results join the conversation. The loop continues until the model answers or spends its token budget.

`tokenBudget` defaults to 100,000 input and output tokens combined. After each response the harness
adds the provider's `tokenUsed` to `tokensUsed`. A response can cross the budget. The harness then
starts no new tools or model calls. Check `budgetStatus` for `exhausted` or `usage_missing`.

Business rules are decision tables in `rules/` (the `evaluate_rules` worker).

## Run locally

    ./start.sh            # installs on first start (uv), then starts the harness in the background
    ./stop.sh             # stops it and its workers

`./start.sh` prints `READY agent http://127.0.0.1:18160/healthz` once the harness answers; `GET /` on the same port
says what it offers (tools, workflows, workers) and which Conductor server it polls. Its log is `.run/agent.log`;
`./start.sh --help` lists the variables it reads.

The harness starts and answers with no Conductor server. The workflows run when `CONDUCTOR_SERVER_URL` is set (in
the environment or `.env`): `./start.sh` then registers them (`scripts/register.sh`) and starts every worker polling
that server, and says so. With a local server:

    conductor server start                                   # the Conductor CLI; note the port it prints
    CONDUCTOR_SERVER_URL=http://localhost:<port>/api ./start.sh
    CONDUCTOR_SERVER_URL=http://localhost:<port>/api sh scripts/run.sh \
      "What is the discount on a 1500 order for a gold customer, and what time is it in Tokyo?"

The workers alone, in the foreground: `uv run python -m harness.main`.

## Test

    sh scripts/check.sh   # ruff, the template's rules over every workflow and tool, pytest (no Conductor needed)

## Configure

Every setting is an environment variable (or a line in `.env`), listed in `.env.example`: `AGENT_PORT` (default
`18160`; pick another when it is taken: `AGENT_PORT=18161 ./start.sh`), `AGENT_HOST`, `CONDUCTOR_SERVER_URL`,
`LOG_LEVEL`. The harness keeps no data of its own: a run's conversation is the workflow's state on Conductor.

## Container

    docker build -t agent-harness .
    docker run -p 18160:18160 -e CONDUCTOR_SERVER_URL=http://host.docker.internal:<port>/api agent-harness

## Add a tool

A worker tool: a function in `harness/`, its `@worker_task` in `harness/workers.py`, `workflows/tasks/<name>.json`
and an entry in `tools/registry.json`. An http tool: an entry with `kind: http` and its `request`. An MCP tool:
nothing; the server's tools are found at run time.
