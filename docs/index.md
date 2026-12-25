# Conductor Software Factory

Start with a local repository, an empty directory, or a GitHub issue. The factory coordinates
coding agents to plan the change, build it on a branch, and check the result.

[Conductor](https://github.com/conductor-oss/conductor) runs every workflow. It stores the state
of each execution, schedules tasks on workers, and records the result of each step. Use the
factory console to steer the team and Conductor to inspect a task or retry a failed step.

**[Verify the stack without an API key](quickstart.md#check-the-stack-without-model-credentials)** · [Start your first build](quickstart.md#run-a-request) · [Explore the workflows](workflows.md) · [Star the factory on GitHub](https://github.com/conductor-oss/conductor-software-factory)

## Choose a workflow

| Goal | Guide |
| --- | --- |
| Turn a request into a brief, mockups, and roadmap | [Product](PRODUCT.md) |
| Build from a repository, issue, or failing pull request | [Work from a link](WORK_FROM_LINK.md) |
| Investigate defects in an existing app | [QA](QA.md) |
| Review a pull request before publishing feedback | [Review](REVIEW.md) |
| Run a repository command | [Chores](CHORES.md) |
| Deploy a finished build to Cloud Run | [Deploy](DEPLOY.md) |

## Configure your installation

- [Worker setup and storage](workers.md) covers local SQLite, distributed PostgreSQL, and worker domains.
- [Models and profiles](model-profiles.md) explains backend and model selection for each role.
- [Permissions](PERMISSIONS.md) describes requests for tools, access, additional budget, and rounds.
- [A2A](A2A.md), [WhatsApp](WHATSAPP.md), and the [supervisor](SUPERVISOR.md) provide ways to start or monitor runs.

## Explore the implementation

See the [workflow input reference](workflow-inputs.md), [worker guide](CODING_AGENT_WORKER.md),
[prompt templates](templates.md), [measurement rules](MEASUREMENT.md), and
[learning evaluations](LEARNING_EFFECTIVENESS.md). The
[contributor guide](https://github.com/conductor-oss/conductor-software-factory/blob/main/AGENTS.md)
explains how to validate a change.
