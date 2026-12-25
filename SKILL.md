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
   links and reviews, and the backend's sign-in or key (`claude login`/`ANTHROPIC_API_KEY`,
   `codex login`/`OPENAI_API_KEY`, `GEMINI_API_KEY` or `gcloud auth application-default login` for Antigravity). `make auth` shows which one each
   backend uses. You can't fix these from here: tell the user.
3. **Write a good request.** `description` says what should exist when the run is done: the language
   and libraries, the scope, and how to tell it works. The swarm plans from it.

## How to start and follow a run

```bash
export CONDUCTOR_SERVER_URL=http://localhost:8080/api
conductor workflow start --workflow swarm -i '{"repoPath":"/abs/path","description":"..."}'
conductor workflow start --workflow swarm -i '{"link":"https://github.com/owner/repo/issues/42"}'
conductor workflow get-execution <workflowId> -c     # status, tasks, output
```

Runs take minutes to hours depending on size; check back periodically rather than polling tightly.
The web console (`make console`, <http://localhost:8750>) shows the same run live: the phase, the
agents working now, each item, the checks and the spend.

The `swarm` output carries `verdict` (`DELIVERED` or `INCOMPLETE`), `delivered`, `branch`, `head`,
`spendUsd`, `rounds`, `phases`, `sourceHandoff` (where the result is), and for a link `pullRequest`,
`ci` and `readyForReview`. Relay the verdict, the branch or pull request, and the spend.

## Useful `swarm` inputs

All optional; every input and default is in [`docs/workflow-inputs.md`](docs/workflow-inputs.md).

- `ceilingUsd` (60): the spend at which the run stops. `maxRounds` (8), `maxWidth` (10 items at once).
- `architects`, `verifiers`, `specs`, `design`: `auto` lets the lead decide the design team, the
  verification gate, the spec (`tla`, `openspec`, `none`) and design documents.
- `publish` (`pr` by default with a link, `none` without), `ready` (`ci`), `ciRounds` (2).
- `modelProfile`: a named model profile ([`docs/model-profiles.md`](docs/model-profiles.md)).
- `continueFrom`: a finished run to build on (the console's **Continue this work**).

## `pr_review`

```bash
make pr-review REPO=owner/name PR=7
conductor workflow start --workflow pr_review -i '{"repo":"owner/name","prNumber":7,"approve":true}'
```

A clean review posts exactly `LGTM` and approves; otherwise it requests concrete changes with anchored
comments. With `approve: true` the draft waits at the `review_gate` WAIT task for an approver
(`approve`, `revise`, `investigate`, `stop`). Output: `event`, `reviewUrl`, `inlineCount`, `costUsd`.

## Guardrails you can rely on

- A run works in a private clone on its own branch; the user's checkout, branch and uncommitted
  changes are never touched.
- Agents are sandboxed: writes stay in the clone, network only to allowed hosts, no `git push`,
  `rm -rf` or `sudo`. Reviewers are read-only.
- Nothing in the swarm waits on a person except a permission request the policy cannot settle
  ([`docs/PERMISSIONS.md`](docs/PERMISSIONS.md)); people steer by message from the console.
- No execution deadlines: work runs until it finishes, someone stops it, or the run's spend reaches
  `ceilingUsd`.

## Boundaries

- A pull request body is always exactly one `## Summary` paragraph.
- Never pass a workflow version when starting a run; there is only version 1.
- Don't edit the run's clone by hand while it runs; steer through the console instead.
