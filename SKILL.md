---
name: software-factory
description: >-
  Drive the Conductor Software Factory: a swarm of coding agents run as durable Conductor workflows.
  Use when the user wants a request built in a repository (a feature, a fix, a whole program), wants work
  done from a GitHub issue, pull request or repository link, wants a finished run shipped as a pull
  request, or wants a pull request reviewed. Triggers the `swarm`, `ship_run` and `pr_review` workflows
  via the `conductor` CLI or the web console; agents run on Claude, Codex or Antigravity.
---

# Conductor Software Factory

A swarm of coding agents that builds a request end to end, durably, in Conductor. You (the assistant)
don't write the code yourself: you **start the right workflow**, follow it, and report the result
(verdict, branch or pull request, spend).

## Choose a workflow

| The user wants to… | Workflow | Required inputs |
|---|---|---|
| Build something in a local repository | `swarm` | `repoPath`, `description` |
| Resolve a GitHub issue, follow up a pull request, or build in a GitHub repository | `swarm` | `link` (plus `description` for a bare repository link) |
| Open a pull request for a finished run | `ship_run` (or the console's **Open pull request**) | `repoPath`, `branch`, `head`, `title` |
| Review an open pull request and post the review | `pr_review` | `repo`, `prNumber` |

## Before starting

1. Confirm the requested repository, scope, provider and spending allowance. Starting a build
   can incur charges. For installation or advice only, use the [quickstart](docs/quickstart.md).
   Never start a paid run just to check the installation.
2. Work from the factory checkout. For a new local install, run `./run.sh`, wait for the
   worker name, and run `make smoke` in a second terminal with the same settings.
   A successful check exercises Conductor and a worker. Avoid starting duplicate workers
   or re-registering definitions on a shared server.
3. Check `make auth` on the worker. This detects local credentials without proving provider
   access. Never request keys in chat. Use the console for single-provider profiles.
   Direct starts with bundled `standard` can require both Claude and Codex.
4. State the deliverable, constraints and acceptance checks in `description`. Before
   starting or retrying, check the console for an existing run of this request.

## How to start and follow a run

Use the [domain-aware launch example](docs/quickstart.md#run-a-request) for a local server.
Set `taskToDomain` to the worker domain printed at startup. For a link, replace `repoPath`
in the input with `link`. A bare workflow start only reaches workers polling the shared queue.
Set `publish: "none"` explicitly unless the user authorizes publication. A GitHub link can
otherwise open a PR automatically. Never start `ship_run`, merge or post a review without
authorization. For a PR review always use the decision gate below.

Follow the execution with `conductor workflow get-execution <workflowId> -c` or the
[local console](http://localhost:8750). Check the phase, agents, checks, and spend.

The `swarm` output carries `verdict` (`DELIVERED` or `INCOMPLETE`), `delivered`, `branch`, `head`,
`spendUsd`, `rounds`, `phases`, `sourceHandoff` (where the result is), and for a link `pullRequest`,
`ci` and `readyForReview`. Confirm the final application verdict even when Conductor says `COMPLETED`.
Report the branch, how to inspect the result, checks, spend and any remaining work.
Keep execution IDs and raw logs out of public comments.

## Useful `swarm` inputs

All optional; every input and default is in [`docs/workflow-inputs.md`](docs/workflow-inputs.md).

- `ceilingUsd` (60) and `maxRounds` (8) set initial allowances. The team requests extensions
  when needed. `maxWidth` (10) limits repair assignments in a round.
- With `auto`, the lead chooses the design team, spec and design documents.
- `verifiers: auto` probes unresolved requirements only. Set `0` to disable optional probes
  or `1` through `4` to request a count.
- `publish` (`pr` by default with a link, `none` without), `ready` (`ci`), `ciRounds` (2).
- `modelProfile`: a named model profile ([`docs/model-profiles.md`](docs/model-profiles.md)).
- `continueFrom`: a finished run to build on (the console's **Continue this work**).

## `pr_review`

Use the [domain-aware review example](docs/quickstart.md#review-a-pull-request) with
`approve: true`. The draft waits for a person to approve, revise, investigate or stop.
Omitting this setting can publish directly to GitHub. Only post when authorized.
Report `event`, `reviewUrl`, `inlineCount`, and `costUsd`.

## If work stops

- For a queued task, check its domain against the active worker before resubmitting.
- For a [permission request](docs/PERMISSIONS.md), report what is waiting and why.
  Budget and round extensions require a decision. Never silently raise the allowance.
- Use [measurement results](docs/MEASUREMENT.md) to distinguish a failing check from
  a missing tool or paused run. Do not bypass the worker's access restrictions.

## Boundaries

- Never turn retrospective lessons into public commits or pull requests.
- Never pass a workflow version when starting a run; there is only version 1.
- Don't edit the run's clone by hand while it runs; steer through the console instead.
