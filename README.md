# Conductor Software Factory

**Turn a request or GitHub issue into a branch you can review.** Coding agents plan the work,
implement independent changes in parallel, run checks, and report what passed and what remains.

## Built on [Conductor](https://github.com/conductor-oss/conductor)

**Conductor is the workflow engine behind every factory run.** It schedules tasks, tracks
dependencies, and stores execution history. The factory supplies the workflows, Python workers,
and web console. If a step fails, you can inspect its inputs and output in Conductor and retry
that step without starting the whole run again.

[Explore Conductor](https://github.com/conductor-oss/conductor) · [Read the workflow guide](docs/workflows.md) · [See the workflow definitions](workers/workflows)

⭐ **If the factory helps you ship something, please [give us a star on GitHub](https://github.com/conductor-oss/conductor-software-factory)!**
You can also [star Conductor](https://github.com/conductor-oss/conductor).

## Quick start

For a first run, use a trusted, single-user machine. The factory uses **SQLite** locally.
You can start without Docker or PostgreSQL.

### 1. Install the tools

Install Git, Make, curl, jq, [uv](https://docs.astral.sh/uv/), Node.js with npm, and Java 21+
for the local Conductor server. The launcher uses uv to provision Python 3.13.

On macOS with Homebrew and the Xcode Command Line Tools installed, run the following.

```bash
brew install uv jq node openjdk@21
export PATH="$(brew --prefix openjdk@21)/bin:$PATH"
```

Install the Conductor CLI and clone the factory.

```bash
npm install -g @conductor-oss/conductor-cli
git clone https://github.com/conductor-oss/conductor-software-factory.git
cd conductor-software-factory
```

### 2. Connect an agent

Choose a backend you have access to. Model calls may incur charges.

| Backend | Sign in or configure a key |
| --- | --- |
| Claude | `claude auth login` or `ANTHROPIC_API_KEY` |
| OpenAI Codex | `codex login` or `OPENAI_API_KEY` |
| Google Antigravity | `GEMINI_API_KEY` or [Vertex AI credentials](docs/model-profiles.md) |

Run `make auth` to check credentials visible in your current shell. For GitHub issues, reviews,
and pull requests, install the GitHub CLI and run `gh auth login`.
Keep keys in your environment or `~/.csf/.env`. See [example settings](.env.example).

### 3. Start the factory

```bash
./run.sh
```

The launcher prepares the Python environments, opens the factory database, starts a local
Conductor server if needed, registers workflows, and starts the console and workers.

- Open **[Software Factory](http://localhost:8750)** to start a run. In **Settings → Models**,
  choose models available to your account.
- Open **[Conductor](http://localhost:8080)** to inspect the local workflow executions and tasks.
- Leave the terminal open. Ctrl-C stops the console and workers launched by this command.
  The Conductor server stays running.

> **Local administrator access**
> Anyone who can reach the local console can operate the factory. Keep the console and the
> local Conductor API on loopback. Avoid shared hosts, public tunnels, and reverse proxies.

### 4. Try a small build

In a second terminal, create an empty folder and copy the absolute path it prints.

```bash
mkdir -p "$HOME/csf-demo"
cd "$HOME/csf-demo" && pwd
```

In the factory console, select **New run**, paste the path into **Repo path**, and enter this
request under **What to build**.

> Build a Python word-count tool using only the standard library. `python wc.py FILE` should
> print line, word, and character counts. With no file, read standard input. For a missing file,
> print a useful error and exit with status 1. Include tests for all three cases.

Select **Start run**. Follow the plan, active agents, checks, and spend on the run page.
The factory initializes Git in an empty directory and works in a separate clone.
When the run finishes, inspect the verdict and branch. You can merge locally, continue the work,
or run QA. For a GitHub repository, you can also open a pull request.

## What can I run?

| Goal | Start here |
| --- | --- |
| Build a feature or fix failing CI | [Build workflows](docs/workflows.md) · [Work from a GitHub link](docs/WORK_FROM_LINK.md) |
| Turn a product idea into a brief, mockups, and roadmap | [Product](docs/PRODUCT.md) |
| Test an existing application and investigate defects | [QA](docs/QA.md) |
| Review a pull request before posting feedback | [Review in the console](docs/REVIEW.md) |
| Run a project command or maintenance task | [Chores](docs/CHORES.md) |
| Ship a finished build to Google Cloud Run | [Deploy](docs/DEPLOY.md) |

**Publishing behavior matters.** A local build defaults to a branch. A build from a GitHub link
can open a pull request automatically. Set `publish` to `none` to keep the result local.
The console holds a pull request review for your decision. Direct `pr_review` workflow calls
default to posting the review unless you pass `approve: true`.

## How a build works

1. **Plan.** The lead architect turns the request into work items, dependencies, and acceptance
   checks. Optional [formal specifications](docs/FORMAL_SPEC_DESIGN.md) describe expected behavior.
2. **Build.** Conductor schedules independent items in parallel. Agents coordinate on a shared
   board, implement changes, and review each item.
3. **Verify.** The [measurement workflow](docs/MEASUREMENT.md) checks the committed tree and
   records results per task. The team repairs failures or reports what remains unresolved.
4. **Deliver and learn.** The result includes the verdict, branch, commit, and spend.
   A retrospective records lessons for future work. Retrospectives [keep lessons in the learning store](docs/workflows.md#where-the-learnings-are-kept) and never open pull requests. [See how learning is evaluated](docs/LEARNING_EFFECTIVENESS.md).

You can steer a run with a message, stop it, or answer a [permission request](docs/PERMISSIONS.md).
Check [workflow inputs](docs/workflow-inputs.md) for the full set of controls.

| Build input | Default | Meaning |
| --- | --- | --- |
| `ceilingUsd` | $60 | Initial spending budget. The team requests more when it cannot fund remaining work. |
| `maxRounds` | 8 | Initial round allowance. Unfinished work can trigger a request for more rounds. |
| `maxWidth` | 10 | Limit on repair items assigned in a round. Independent tasks can run concurrently. |
| `specs` | `auto` | Let the lead choose, or specify `tla`, `openspec`, or `none`. |

## Configuration and troubleshooting

The default home is **`~/.csf/`**. It contains `factory.sqlite3`, optional `.env` settings,
and `logs/workers.log`. Export `CSF_HOME` before launch to select another absolute directory.
See [home and migration](docs/workers.md#factory-home) before upgrading.

| If you need to… | What to do |
| --- | --- |
| Start a run from the command line | Use the [worker-domain example](docs/quickstart.md#run-a-request). A request with no domain may stay queued. |
| Diagnose a queued task | Check the worker log and confirm the task domain matches the worker shown at startup. |
| Fix a missing workflow | Check `CONDUCTOR_SERVER_URL`, then run `make register` against that server. |
| Connect several machines | [Configure shared PostgreSQL](docs/workers.md#shared-postgres) and point the console and workers at the same Conductor server. |
| Keep an existing local PostgreSQL installation | Set `FACTORY_STORAGE=postgres` before launch. An existing `FACTORY_PG_DSN` or `SWARM_BLACKBOARD_PG_DSN` also selects PostgreSQL when storage is unset. |
| Change the local Conductor server database | `CONDUCTOR_BACKEND` controls the server independently. Its PostgreSQL option needs Docker. Switching backends does not migrate data. |
| Run only one service | Use `./start_workers.sh` or `make console` with an existing server. Avoid duplicate workers on the same domain. |

The console uses separate Anthropic credentials for optional features such as answering questions
about runs. Without those credentials, you can still send messages to the whole team.

## Explore the project

- [Documentation index](docs/index.md) · [Quickstart](docs/quickstart.md) · [Worker setup](docs/workers.md)
- [Agent-to-agent API](docs/A2A.md) · [Assistant skill](SKILL.md) · [WhatsApp](docs/WHATSAPP.md) · [Supervisor](docs/SUPERVISOR.md)
- [App templates](docs/APP_TEMPLATES.md) · [App launch](docs/APP_LAUNCH.md) · [App authentication](docs/APP_AUTH.md) · [UX themes](docs/UX_THEMES.md) · [Platform support](docs/STACKS.md)
- [Model profiles](docs/model-profiles.md) · [Prompt templates](docs/templates.md) · [Worker reference](docs/CODING_AGENT_WORKER.md)

## Contributing

Start with [AGENTS.md](AGENTS.md) and the [worker development guide](workers/README.md).
Run `make validate lint` to check workflow JSON, Python, and shell syntax. Verify behavior with
a live evaluation in an isolated environment. Include the scenario and outcome in your pull
request and keep credentials, private paths, and internal execution IDs out of public reports.

For suspected vulnerabilities, [report privately](SECURITY.md).

[Report a bug or propose a feature](https://github.com/conductor-oss/conductor-software-factory/issues)

## License

[Apache License 2.0](LICENSE) · [Notices](NOTICE)
