# Conductor Software Factory contributor guide

This repository contains the open-source factory. A request runs as a Conductor workflow.
Python workers execute its tasks. The console reads the same boards and calls the same shared logic.

## Public contributions

[Conductor](https://github.com/conductor-oss/conductor) owns workflow execution, scheduling,
and task history. Change the definitions here when changing how the factory orchestrates work.

Keep private identifiers in local evaluation notes. In public issues, examples, commits, and
pull requests, use synthetic identifiers, reserved example domains, and paths relative to
the repository or `$CSF_HOME`. Check staged files, screenshots, archives, and Git author
metadata before publishing. Preserve license notices and contributor attribution.
Labels such as `R001` in source comments are anonymous references to examples. They cannot
be used to look up Conductor executions.

Keep retrospective lessons in the configured learning store. Never automate changes to
shared prompts, Git pushes or pull requests from retrospective evidence.

## Start here

For setup and first use, follow the [quickstart](docs/quickstart.md). To operate the factory from an assistant, see [SKILL.md](SKILL.md). The steps below apply to changes to the factory itself.

1. Read the requested behavior and the relevant [documentation](README.md). Check the working
   tree for existing edits. Preserve unrelated work.
2. For a defect, start with the failing execution and its board. Identify the producer, the value
   it emitted, the consumer, the expected value and the resulting behavior.
3. Trace the affected paths from intake through design, planning, implementation, review,
   verification, measurement, QA, delivery and follow-up. Check separate prompts and backends.
4. Fix the shared cause. Prefer extending an existing function, task or input. Add a task only
   when independent retry, tracking or reuse warrants it. Explain why any new branch or flag is needed.
5. Compare the same scenarios before and after the change. Follow [Verification](#verification)
   and [Reporting](#reporting) before declaring the work complete.

**Workflow changes need permission.** There are two ways to change a workflow, a generated graph or a
running execution. Either show the user the exact change first, wait for approval and then make it.
Or the user tells you which change to make, and you make that one. Showing it means the tasks, loops
or branches that are added, removed or rewired, where they go and what they cost in time and money.
Show each change separately, in a message with nothing else in it. Be clear and as short as possible.
Add nothing beyond what was approved or asked for. If an answer is unclear, ask again.

**Protect active runs.** Never stop, restart or replace a service an active run depends on
unless the user asks. Use an isolated checkout and services for live evaluations when needed.
Never commit credentials, local environment files, database contents, board exports or
`workers/state/`. Keep private hostnames and execution identifiers out of public examples.

## Where to make changes

| Change | Entry point and convention |
| --- | --- |
| Shared behavior | Put reusable logic in `workers/common/`. Keep pure functions independent of Conductor. |
| Worker task | Add a thin `@worker_task` wrapper returning `ok(...)` or `fail(...)`. Import it in the worker package's `__init__.py`, add `workers/workflows/taskdefs/<name>.json` and wire it into the workflow. |
| Workflow | Edit `workers/workflows/*.json`. Check static and generated definitions and all callers. |
| Agent instructions | Edit `workers/defaults/prompts/*.md`. Workers read these at runtime. Check build, QA, product and deploy prompts separately. |
| Console | Add the action and route in `console/app.py`. Call the API from `console/console.html`. Reuse worker logic. Check `console/whatsapp.py` for shared actions. |
| Configuration | Read settings from the environment. Document defaults in `.env.example` and the relevant guide. Model and policy defaults live in `workers/defaults/*.json`. |
| Templates and themes | Use `app-templates/` and `ux-themes/`. Follow [App launch](docs/APP_LAUNCH.md) and [App templates](docs/APP_TEMPLATES.md). |

Use the conventions of the surrounding code. Write comments that explain the failure mechanism
or constraint behind a decision. Name tests as sentences describing observable behavior.
When a change removes the cause of a stored learning, retract that learning in the same change.

## Local commands

Run from the repository root. Follow the [quick start](docs/quickstart.md) for prerequisites.

| Command | Purpose |
| --- | --- |
| `make auth` | Check local credential selection from the worker shell and private settings. |
| `make smoke` | After startup, verify a real worker task without a model call. This verifies routing only. |
| `./run.sh` | Prepare the local stack and start the console and workers. Open the local administrator console at `http://localhost:8750`. Keep it on loopback. |
| `make workers` or `make console` | Start one service separately. Avoid duplicate workers on the same domain. |
| `make register` | Register changed workflows and task definitions. Confirm `CONDUCTOR_SERVER_URL` points to the intended server first. |
| `make validate lint` | Validate JSON, compile Python and check shell syntax. |
| `python scripts/audit_no_hidden_timeouts.py` | Check for hidden deadlines. Resolve every violation. |

The console reads the page and environment at startup. Restart it after changing either when
safe. Supervised workers with reload enabled hand off on changes to `workers/**` or
`console/*.py`. They reread the environment while keeping the original server and credentials.
Editing `$CSF_HOME/.env` (default `~/.csf/.env`) alone requires a safe fleet restart. See [Workers](docs/workers.md).

## Workflow contracts

### Conductor workflow version policy

Maintain exactly **version 1** for each workflow. Edit it in place. Omit versions from all
starts, including subworkflows and generated requests. Registration removes obsolete versions
once their running or paused executions finish. Follow [Workflow versioning](docs/workflow-versioning.md).

### Task contracts and graphs

- Every caller supplies each input a task reads or the task documents why it is optional.
  Trace outputs through `outputParameters` to the final reader. Classify work using declared
  `flow`, `kind`, `level` and `fixes`. Never infer meaning from words in an item ID.
- Keep registered workflows free of `JSON_JQ_TRANSFORM`. Compute structured outputs in workers,
  use `SET_VARIABLE` for state and `SWITCH` for routing.
- Represent dependencies in Conductor. Fork independent work together. Start dependents as
  soon as prerequisites allow. Use task chains for serial work. Never hide sessions, tests or
  checks in a worker pool or a hand-ordered loop.
- Use `workers/swarm/tasks.py` for round graphs. Share one context in the graph input. Keep large
  values out of workflow variables and read attempts from task outputs. Justify forks with live timings.
- An item's first successful build can release dependents during review. If that session did
  not finish, wait for its own loop. Rework rejected items in that loop. Budget and available
  sessions bound concurrency. Avoid barriers between unrelated items.

## Rounds, permissions and human input

Keep build round decisions in `workers/common/round_rules.py`. The worker gathers inputs and
applies the decision. Apply the same funding and continuation rules to QA and product.

- Account for every failed check. The lead can fix it, correct or retire an invalid check with
  a reason, or assign a repair. Preserve the requirement. Group remaining failures by area,
  prioritize the least assigned groups and escalate repeated work one rung.
- Drop a lead repair only when a named check was red at review and all its targets are now
  green. Keep independent work and carry unstarted items forward. Never run an empty round.
- Put every item in the graph. Use one total spend limit per run, including delegated work.
  Never divide it into round, role, model or session allowances. Check the balance before paid
  work and on usage updates. Preserve completed work and session checkpoints on exhaustion.
  Verify changes with `make prove-budget`. Never accept an agent error as completed work.
- Ask for more budget as soon as an item must wait. Resume affordable work immediately when
  funds become available. Withdraw unused requests. Ask for rounds only when progress is blocked.
  With work outstanding, wait for a decision before ending incomplete. A denial ends the run
  with its current results. Propagate the actual delivery verdict through finish and output.
- Swarm workflows must never include `WAIT`, human availability inputs or manual approval gates.
  The lead owns planning, checks and lead files. Reviewers accept items. The architect resolves
  disputes. Humans can monitor, steer, stop or terminate runs. Escalations are informational.
- For a missing permission, consult prior decisions, standing grants and policy first. Ask once
  and wait for the authorized decision through the [permissions API](docs/PERMISSIONS.md) or
  [WhatsApp](docs/WHATSAPP.md). The separate PR review gate is described below.

## Measurement and repair

- Give each implementation an independent review. Link items to checks and record the actual
  assertion and a counterexample. Keep the architect focused on failures, coverage gaps,
  integration questions and required judgments. The measurement and delivery tasks share
  the same evidence rules. An automatic verifier needs a named unresolved requirement.
  See [the review decision](docs/MEASUREMENT.md#when-a-round-needs-the-architect).

Read [Measurement](docs/MEASUREMENT.md) before changing check execution. Keep planning in
`workers/common/measure_plan.py` and orchestration in `workers/swarm/measure.py`.

- Every executable check, including spec proof and conformance, goes through the planner.
  Each runs as a visible, independently retryable Conductor task. Recompute cheap in-process
  facts. Checkpoint results and completed replay walks immediately. Retries resume unfinished
  work. A cancelled or failed attempt stops its checks and records no further results.
- The baseline runs no checks. After building new work, measure the full build scope once.
  Build owns unit and component integration checks and one smoke per platform. QA owns journeys,
  load, performance and screen comparisons. Follow [QA](docs/QA.md) for its separate runner.
- Reuse exact-tree passes for the same command across clones. Reuse failures only in the same
  clone on the same tree and command, excluding stopped checks and subsequent permission grants.
  Include the spec hash in spec commands. Retain reused results as the clone's latest measurement.
- A fix names `fixes` or declares kind `fix`, `repair` or `defect`. Fix-only rounds and lead
  reviews rerun failed, new or changed checks and carry eligible passes. Delivery accepts the
  last all-green measurement, including carried passes, without rerunning it. See
  [the measurement model](formal/measurement/.cc/spec/MeasurePlan.tla) for the exact invariants.
- Run a fix's named checks before review as individual `check_run` tasks. Return failures with
  their output to the implementer. Use `fixCommand` when provided in ordinary builds, otherwise
  run the check itself. Agents never run the acceptance suite.
- For CI or PR repairs, require concrete selectors in `fixCommand` for item acceptance, round
  measurement and post-review verification. An explicit argument-free lead script under
  `.cc/checks/` is valid. A bare `command` is insufficient. Record the selector with its result.
  Surface **Test target unresolved** before running a broader suite or accepting an unresolved fix.
- If a previously passing check fails, retry it once alone. A second failure stays red.
  An isolated pass is intermittent. Count it as passing, schedule it alone in future and pass
  the result through workflow output to QA.
- Validate a new verifier probe's own file or case before scheduling and again before execution.
  Copy only the submitted file to the clean tree. Return invalid probes within budget, collect
  sibling results and preserve distinct defects under one requirement. Mutations of existing
  checks use the lead's repair target.
- Request missing tools and wait for the permission outcome. Only a reproduced defect blocks
  delivery. List unresolved probes and reasons in the verification report for follow-up and
  leave them eligible for a later attempt.

## Execution and storage

Use `workers/common/exec.py`, `check_execution.py` or `check_execution.inherited_environment()`
for child processes. Preserve Java, Go, Python, Ruby and Node toolchains in inherited
and isolated environments. Use the project's pinned TypeScript compiler through npm or npx.

### Conductor timeout policy

- Keep workflow and task timeouts zero or unset. Never impose hidden deadlines in subprocesses,
  shell commands, HTTP requests, leases or result updates. Diagnose unavailable workers via
  registration, polling and queue state. The batch poll response bound applies only to polling.
  Inhibit idle sleep for the full duration of active tasks.
- Checks stop for inactivity only after 300 seconds with no output and negligible CPU, or for
  a substantial overrun against passing history. Retry an overrun without a budget. Respect
  cancellation and the model size limits `MAX_TRANSITIONS` and `MAX_DIVERGING`.

### Storage

- Resolve factory paths with `common.csf_home`. Keep configuration, logs, state and caches outside the checkout.
- Default to local SQLite. Honor explicit `FACTORY_STORAGE` and select PostgreSQL automatically
  when a factory DSN is configured and storage is unset. For PostgreSQL resolve `FACTORY_PG_DSN`, then
  `SWARM_BLACKBOARD_PG_DSN`, then `postgresql://localhost/software_factory`. Report outages
  directly. Never silently fall back to files. Distributed workers share board and learning stores.
- Preserve keys, bytes and reads across storage backends. Keep file imports idempotent and
  leave existing keys untouched. Keep `make board-postgres` and `make learnings-postgres`
  safe to rerun. Use `FACTORY_STORAGE=files` with isolated directories for
  offline evaluations and a scratch database for PostgreSQL. Never exercise the operator's ledger.

## Verification

**Use live evaluations or end-to-end runs for every change.** Do not run unit tests or cite
them as evidence. A step replay can diagnose a defect. A change to run behavior requires
a real run with execution and board evidence. Exercise every affected caller, worker backend,
downstream consumer and delivery path. Include a previously working scenario.

| When changing | Additional evidence |
| --- | --- |
| Graphs | Generated definition and execution start and end times showing dependency order and concurrency. |
| Measurement | Live check results with durations, reuse and carry decisions. Run `python scripts/replay_measurements.py`. For rule changes, update the model and planner together and run `make prove-measurement`. |
| Round rules | Update the [round model](formal/rounds/.cc/spec/Rounds.tla) and implementation together. Run `make prove-rounds`. Both formal proofs must catch their mutants and replay traces against the implementation. |
| Repair targeting | Replay a real run or use a small Conductor execution with an unrelated failing sentinel. Verify the exact selector used. |
| Learning selection, writing or promotion | Run `make prove-learnings`. Compare delivered artifacts on the same assignment with and without the rule. Retain both arms and failures. Evaluate each proposed global rule for its role. See [Learning effectiveness](docs/LEARNING_EFFECTIVENESS.md). |
| Storage | Compare SQLite, file-backed and scratch PostgreSQL reads, writes and repeat imports. Use `SWARM_TEST_PG_DSN` only for an isolated evaluation database. |
| App launch defaults | Start and stop a freshly generated project. Generated projects can replace their launch files. Scaffold checks are never automatic build acceptance requirements. |

## Pull requests and reviews

Route all factory-created or reused PRs through `pr_create`. Write exactly one `## Summary`
section with one paragraph of at most 500 characters. For templated issues use the first
substantive description field. Omit markers, issue-closing directives, warnings, cost data,
task lists and verification reports. Never use `gh pr create --fill`.

For [PR review](docs/REVIEW.md), request specific corrections only. A clean approval posts
exactly `LGTM` with no inline comments. Approval with findings includes only the selected
comments. Request changes posts the approver's exact feedback as `REQUEST_CHANGES` without
another approval cycle. An open review gate publishes nothing.

## Reporting

Account for each requested outcome. Resolve gaps within scope. Lead with any missing work
or external blocker and the concrete action needed to remove it. For each affected path,
record the before and after behavior, a public scenario label, relevant sanitized board evidence
and regressions. Explain exclusions with the contract that rules them out. Mark every
unexercised path **unverified**. Keep execution IDs and raw evidence in private notes.

For speed claims, hold workload, tree, model and resources constant. Compare wall time,
required work, checks and verdicts. Claim end-to-end improvement only after measuring
from request through delivery.
