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

1. **The stack must be up.** `conductor workflow list` reaches the server; `conductor workflow get swarm`
   shows the definition. If definitions are missing or changed, run `make register`; if the workers are
   down, tasks queue and wait: start them with `./run.sh` or `make workers`.
2. **Credentials live in the workers' environment**, not yours: `gh auth login` (or `GH_TOKEN`) for
   links and reviews, and the backend's sign-in or key (`claude auth login`/`ANTHROPIC_API_KEY`,
   `codex login`/`OPENAI_API_KEY`, `GEMINI_API_KEY` or `gcloud auth application-default login` for Antigravity). `make auth` shows which one each
   backend uses. You can't fix these from here: tell the user.
3. **Write a good request.** `description` says what should exist when the run is done: the language
   and libraries, the scope, and how to tell it works. The swarm plans from it.

## How to start and follow a run

Use the [domain-aware launch example](docs/quickstart.md#run-a-request) for a local server.
Set `taskToDomain` to the worker domain printed at startup. For a link, replace `repoPath`
in the input with `link`. A bare workflow start only reaches workers polling the shared queue.
Use `publish: "none"` for a local result when the user has not authorized publishing.

Follow the execution with `conductor workflow get-execution <workflowId> -c` or the
[local console](http://localhost:8750). Check the phase, agents, checks, and spend.

The `swarm` output carries `verdict` (`DELIVERED` or `INCOMPLETE`), `delivered`, `branch`, `head`,
`spendUsd`, `rounds`, `phases`, `sourceHandoff` (where the result is), and for a link `pullRequest`,
`ci` and `readyForReview`. Relay the verdict, the branch or pull request, and the spend.

## Useful `swarm` inputs

All optional; every input and default is in [`docs/workflow-inputs.md`](docs/workflow-inputs.md).

- `ceilingUsd` (60) and `maxRounds` (8) set initial allowances. The team requests extensions
  when needed. `maxWidth` (10) limits repair assignments in a round.
- `architects`, `verifiers`, `specs`, `design`: `auto` lets the lead decide the design team, the
  verification gate, the spec (`tla`, `openspec`, `none`) and design documents.
- `publish` (`pr` by default with a link, `none` without), `ready` (`ci`), `ciRounds` (2).
- `modelProfile`: a named model profile ([`docs/model-profiles.md`](docs/model-profiles.md)).
- `continueFrom`: a finished run to build on (the console's **Continue this work**).

## `pr_review`

Use the [domain-aware review example](docs/quickstart.md#review-a-pull-request) with
`approve: true`. The draft waits for a person to approve, revise, investigate or stop.
Omitting this setting can publish directly to GitHub. Only post when authorized.
Report `event`, `reviewUrl`, `inlineCount`, and `costUsd`.

## Guardrails you can rely on

- A run works in a private clone on its own branch; the user's checkout, branch and uncommitted
  changes are never touched.
- Agents are sandboxed: writes stay in the clone, network only to allowed hosts, no `git push`,
  `rm -rf` or `sudo`. Reviewers are read-only.
- Nothing in the swarm waits on a person except a permission request the policy cannot settle
  ([`docs/PERMISSIONS.md`](docs/PERMISSIONS.md)); people steer by message from the console.
- Check the outstanding permission requests and [measurement rules](docs/MEASUREMENT.md)
  before diagnosing a blocked run.

## Boundaries

- A pull request body is always exactly one `## Summary` paragraph.
- Never pass a workflow version when starting a run; there is only version 1.
- Don't edit the run's clone by hand while it runs; steer through the console instead.
