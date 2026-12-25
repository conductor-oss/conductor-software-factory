# Conductor Software Factory

A swarm of coding agents, run as durable [Conductor](https://conductor-oss.org/) workflows. Give it a
request and a repository, or a GitHub issue, pull request or repository link, and it plans, builds,
proves and delivers the work on a branch of its own. Every step is observable and retryable.

## What it provides

- A lead architect that plans the work and writes acceptance checks, with an optional design team and
  an optional spec (TLA+ or OpenSpec) proven before building.
- Rounds of parallel build items in one shared clone, each reviewed as it lands, with dependent items
  starting the moment their dependencies are accepted.
- Model tiers chosen per item from what worked before in the same repository, climbing within a round
  when an attempt is not accepted.
- Claude, Codex and Antigravity backends, selectable per role through declarative profiles.
- A web console to launch runs, watch the agents, steer by message, approve permission requests, and
  ship the result.
- Pull request review that posts `LGTM` or concrete change requests.
- No runtime deadlines in workflows, task definitions, workers, subprocesses or HTTP clients.

## Workflow loop

```text
request or link ──swarm──▶ delivered branch ──ship_run──▶ pull request ──pr_review──▶ review
```

## Next steps

- [Quickstart](quickstart.md): start the stack and run a first request.
- [Workflow guide](workflows.md): the swarm, the console, shipping, and pull request review.
- [QA](QA.md): a test team for code that already exists: functional, browser, visual, accessibility, chaos
  and performance tests, and a report.
- [Product](PRODUCT.md): a product team that decides what should be built from a request as short as "a CRM":
  a brief, a bar, mocks and a roadmap in a `product/` folder. It builds and tests nothing.
- [Deploy](DEPLOY.md): any finished build on Google Cloud Run, as a fixed sequence: packaged by recipe, a new
  revision health-checked before it takes traffic, watched after, and rolled back if it does not hold.
- [Review](REVIEW.md): a reviewer agent drafts one review of a pull request, with your notes as its focus;
  nothing is posted on GitHub until a person decides on the review's page.
- [Workflow input reference](workflow-inputs.md): every input with its exact default.
- [Work from a link](WORK_FROM_LINK.md): GitHub issues, pull requests and repositories.
- [Specs](FORMAL_SPEC_DESIGN.md): TLA+, OpenSpec, or none.
- [Platform packs](STACKS.md): languages, toolchains, browsers and devices.
- [Permission requests](PERMISSIONS.md): what waits for an approver, and how one decides.
- [Models and profiles](model-profiles.md): role mapping, policy files, model catalog and costs.
- [Prompt templates](templates.md): the built-in prompts and how a repository replaces them.
- [Worker and backend reference](CODING_AGENT_WORKER.md): the `coding_agent` worker, guardrails,
  backends and git/GitHub operations.
- [Supervisor](SUPERVISOR.md): a model that checks every run in flight on a schedule, nudges stuck runs and
  sends updates over iMessage and Slack.
- [Worker machines](workers.md): one central Conductor and workers on several machines; worker domains,
  the console on its own machine, the shared Postgres.
- [Workflow versioning policy](workflow-versioning.md): the single-version deployment rule.
- [Repository README](https://github.com/conductor-oss/conductor-software-factory/blob/main/README.md)
  and the [agent skill](https://github.com/conductor-oss/conductor-software-factory/blob/main/SKILL.md).
