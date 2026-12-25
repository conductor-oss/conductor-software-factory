# Quickstart

## Prerequisites

- `make`, `uv` (provisions Python 3.13), Java 21+, `jq`, `curl`, and the `conductor` CLI.
- A reachable Conductor server, or permission for `./run.sh` to start one locally.
- At least one agent backend:
  - Claude: `claude login` or `ANTHROPIC_API_KEY`
  - Codex: `codex login` or `OPENAI_API_KEY`
  - Antigravity: `GEMINI_API_KEY`, or `gcloud auth application-default login` with `GOOGLE_CLOUD_PROJECT`
    (Vertex AI), or `GOOGLE_API_KEY` (Vertex AI express); `ANTIGRAVITY_AUTH` picks one (docs/model-profiles.md)
- An authenticated `gh` CLI to work from GitHub links or review pull requests.

`make auth` shows which credential each backend will use.

## Start the stack

The factory creates `~/.csf/factory.sqlite3` automatically. Use `~/.csf/.env` for optional
settings or [set a different home](workers.md#factory-home) before launching. A single-machine
install needs neither PostgreSQL nor Docker. If you already use the local PostgreSQL database
`software_factory`, set `FACTORY_STORAGE=postgres` in `.env` to keep using it.
See [storage options](workers.md#shared-postgres) for an existing DSN or distributed workers.

From the repository root:

```bash
./run.sh
```

Open **http://localhost:8750**. That one command starts the console **and** workers;
there is no second terminal to start. It installs dependencies, checks the factory database and
registers definitions with the configured Conductor API (starts local OSS Conductor if needed).
Use `PORT` to change the console port. Ctrl-C stops this console and fleet; restart the command after
source changes. The Conductor server stays running.

To attach **just your laptop's workers** to an existing installation, set `CONDUCTOR_SERVER_URL`,
`FACTORY_PG_DSN` and, for authenticated Conductor, `CONDUCTOR_AUTH_KEY` and `CONDUCTOR_AUTH_SECRET`, then
run `./start_workers.sh`. Use the `?worker=` link it prints to select your machine in the console.
The dashboard opens as the local administrator. Only run the console on a trusted single-user host.
Keep it on loopback. Scripts posting console actions must send the matching Origin header.
[Agent calls](A2A.md) require a bearer key.

## Run a request

In the console press **New run**, give the absolute path of a repository (an empty directory works:
the first step makes it a git repository) and say what should exist when the run is done, or paste a
GitHub issue, pull request or repository link. Then watch it on the run page.

From the command line against a local, unauthenticated Conductor, use the worker domain printed at startup. The console sets `taskToDomain` for you; a bare CLI start does not.

```bash
export CONDUCTOR_SERVER_URL=http://localhost:8080/api
WORKER=my-laptop  # replace with the printed domain
jq -n --arg worker "$WORKER" --arg repo "$PWD/my-first-project" \
  '{name:"swarm",taskToDomain:{"*":$worker},input:{repoPath:$repo,description:"Build a Python word-count CLI with tests"}}' | \
  curl -fsS "$CONDUCTOR_SERVER_URL/workflow" -H 'Content-Type: application/json' -d @-
```

The run works in a private clone under `<repoPath>/.cc-worktrees/swarm-<run>` on a branch of its own;
your checkout's branch and uncommitted changes are never touched. When it finishes, the console's
result card shows the branch and offers **Open pull request**, **Merge into &lt;branch&gt;** or
**Continue this work**. `conductor workflow get-execution <workflowId> -c` and the Conductor UI at
<http://localhost:8080> show the same run.

Useful inputs (all optional; see [the input reference](workflow-inputs.md)):

- `ceilingUsd` (default 60): the spend at which the run stops.
- `maxRounds` (default 8) and `maxWidth` (default 10: how many repair items the harness hands out in a round; it no longer limits how many items run at once).
- `architects`, `verifiers`, `specs`, `design`: the design team, the verification gate, the spec kind
  and whether design documents are written; `auto` lets the lead decide.

## Review a pull request

```bash
make pr-review REPO=owner/name PR=7
```

A clean review posts `LGTM` and approves; otherwise it requests concrete changes. Add
`"approve": true` to the input (with `conductor workflow start --workflow pr_review`) to hold the draft
review at a gate for a person to approve, revise, investigate or stop.

## Runtime deadlines

There are none. Workflows and task definitions use zero or unset timeouts, and workers do not wrap
agent sessions, git, checks or HTTP requests in wall-clock deadlines. Work runs until it finishes or
someone stops it; a check that prints nothing and uses no CPU for 300 s is stopped and reported
stalled.
