# Workers

The Conductor workers of the Software Factory: the `coding_agent` session runner, the swarm's
orchestration tasks, git and GitHub operations, and model-policy resolution. Setup, the console and
the workflows are described in the [repository README](../README.md) and [`../docs`](../docs/index.md).

## Running the workers

For a first installation use the [quickstart](../docs/quickstart.md) and run `make smoke`
after the worker starts. The commands below are alternatives for an existing Conductor
server. Run them from the factory root.

```bash
make workers          # supervised: restarts on a crash, reloads when workers/** changes
# or directly:
CONDUCTOR_SERVER_URL=http://localhost:8080/api workers/.venv/bin/python workers/main.py
```

`WORKER_MODULES` (comma-separated, default `coding_agent,gitops,swarm,model_policy`) selects which task
modules load; the default covers every workflow. `coding_agent` drives the agent sessions (the heavy
module); `gitops`, `swarm` and `model_policy` are light. Split them across hosts with `WORKER_MODULES`
if desired; a run's clone lives on the host's filesystem, so the swarm's tasks and its sessions must
share it (one host, or a shared volume).

`main.py` refuses an overlapping deployment for the same Conductor URL. Each task type has one poller;
`CONDUCTOR_POLL_TIMEOUT_MS` (default `5000`) sets server long polling and `CONDUCTOR_POLL_INTERVAL_MS`
(default `500`) the empty-queue backoff. Each poll waits at most the long-poll timeout plus 30 s for its
response, then polls again. `CONDUCTOR_WORKER_THREADS[_<TASK>]` raises how many tasks of a type run at
once (`coding_agent` defaults to 32, the most any type runs).

After changing a workflow or task definition, run `make register`.

## Backends

Every coding session selects its engine through the model policy (or `agent`); if unset it is inferred
from the model id: `gpt-*`/`o*`/`codex-*` → codex, `gemini-*` → antigravity, else claude. All three return
the same result contract (status, result, structured output, turns, tokens, cost), so they are
interchangeable and mixable within one run. See
[`../docs/CODING_AGENT_WORKER.md`](../docs/CODING_AGENT_WORKER.md) §11.

## Guardrails

Agents run locked down: an OS sandbox (writes confined to the run's clone, network only to allowed
hosts), a write-boundary guard, a fixed tool allowlist (no `rm -rf`, `sudo` or `git push`), and turn
and spend circuit breakers. Reviewers run read-only. A command that runs past its limit is never moved
to the background. Details in [`../docs/CODING_AGENT_WORKER.md`](../docs/CODING_AGENT_WORKER.md) §5–§6.

## Layout

```
main.py          entrypoint: loads WORKER_MODULES, starts the Conductor pollers
swarm/           the swarm: intake and publishing from a link (link.py), planning, rounds, items,
                 measurement, verification (tasks.py, spec.py, team.py, verify.py), permission
                 requests (approval.py), repository memory across runs (memory.py)
coding_agent/    @worker_task("coding_agent"): one sandboxed agent session on any backend
gitops/          git_clone, git_push, pr_create, pr_checkout, pr_comments, pr_diff,
                 pr_submit_review and the pr_review decision tasks
model_policy/    @worker_task("model_profile_resolve"): validates and resolves declarative profiles
common/          shared code: backends (coding_agent, codex, antigravity), git and GitHub, the board
                 (blackboard, team_board, team_channel), checks (check_execution, test_budget,
                 conformance, formal), platform packs (stacks, browser_service, device_service),
                 model ladder (rung_policy), prompts (templating), permissions, cost and progress
defaults/        the shipped prompts (prompts/<key>.md) and the guardrail and model defaults
workflows/       swarm, swarm_item, ship_run, pr_review (+ taskdefs/)
tests/           unit tests (make test)
```
