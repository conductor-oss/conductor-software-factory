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

**New here?** First [verify the stack without an API key](#2-verify-the-stack).
Then [build a small local tool](#4-try-a-small-build) with one model provider.
The [step-by-step guide](docs/quickstart.md) includes troubleshooting and shutdown.

For a first run, use a trusted, single-user machine. The factory uses **SQLite** locally.
You can start without Docker or PostgreSQL.

### 1. Install the tools

Use macOS or Linux with Bash, Git, Make, curl, jq, [uv](https://docs.astral.sh/uv/), Node.js with npm, and Java 25+
for the local Conductor server. The launcher uses uv to provision Python 3.13.

On macOS with Homebrew and the Xcode Command Line Tools installed, run the following.

```bash
brew install uv jq node openjdk@25
export PATH="$(brew --prefix openjdk@25)/bin:$PATH"
```

Install the Conductor CLI and clone the factory.

```bash
npm install -g @conductor-oss/conductor-cli
git clone https://github.com/conductor-oss/conductor-software-factory.git
cd conductor-software-factory
```

Check your terminal before starting the factory. See the [setup guide](SETUP.md) for PATH,
Java, project tools and Docker troubleshooting. Use `./doctor.sh --docker` for container projects.

```bash
./doctor.sh
```

### 2. Verify the stack

In the repository root, run the launcher and leave that terminal open.

```bash
./run.sh
```

It installs Python dependencies, starts Conductor if needed, registers workflows and
starts the console and workers. The first start downloads the server. Wait for the
**Worker** line. Open the [factory console](http://localhost:8750).

In a second terminal in the same repository, run the following. If you customized the
server URL or worker domain, use the same settings in both terminals.

```bash
make smoke
```

Look for **COMPLETED**. Copy the printed execution ID into [Conductor](http://localhost:8080)
to see a real worker resolve the bundled model profile. This check makes no model call
and edits no project. Messages about missing model credentials are expected at this point.

> **Local administrator access**
> Anyone who can reach the console can operate the factory. Keep the console and
> Conductor on loopback. Use a trusted single-user machine and trusted repositories.

### 3. Connect one agent

For a build, choose one row. If you need to add credentials, stop the launcher with
Ctrl-C, sign in with the provider CLI or set the key in your shell or `~/.csf/.env`,
then run `make auth` and restart `./run.sh`. The settings file is sourced by Bash.
Keep it private and only use settings you trust.

| Provider | Sign in or configure a key | Console model profile |
| --- | --- | --- |
| Claude | `claude auth login` or `ANTHROPIC_API_KEY` | `anthropic-standard` (default) |
| OpenAI Codex | `codex login` or `OPENAI_API_KEY` | `openai-standard` |
| Google Antigravity | `GEMINI_API_KEY` or [Vertex AI](docs/model-profiles.md) | `google-standard` |

`make auth` checks for credentials locally. It cannot verify model access or billing.
Check **Settings → Models** for model IDs your account can use. For GitHub operations,
install the GitHub CLI and run `gh auth login`. The local demo needs no GitHub login.

### 4. Try a small build

Create a new directory outside the factory and copy the printed path.

```bash
mktemp -d "$HOME/csf-demo.XXXXXX"
```

In **New run**, paste the path into **Repo path**, leave **Link** empty, and paste
the following into **What to build**.

> Build a Python word-count tool using only the standard library. `python3 wc.py FILE`
> should print line, word and character counts as three space-separated integers.
> Count newline characters as lines. With no file, read standard input. For a missing
> file, print a useful error and exit with status 1. Include tests for all three cases.

Select your **Model profile** under **Advanced settings**. Under **Version control**,
set **Publish** to `none`. Review **Spend ceiling $** before selecting **Start run**. The initial budget
defaults to $60. Model calls can cost money, and the team can ask for more budget.

Watch the plan, agents, checks and spend. The factory initializes Git in the empty
directory and builds on a branch. When the verdict is **DELIVERED**, review the
changes and use **Merge into** on the result card to bring them into the demo folder.
From that folder, run the following with Python 3.

```bash
printf 'hello world\n' | python3 wc.py
# Expected output: 1 2 12
```

[If the run stalls or the files are missing](docs/quickstart.md#troubleshooting),
check the worker, approvals and result branch. When finished, Ctrl-C stops the launcher.
`make server-stop` stops the local Conductor server if no other runs depend on it.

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

The console, factory API and A2A Build agent launch [`swarm_coder`](docs/workflows.md#build).
The [build workflow contract](docs/proposals/swarm_coder/README.md) covers the planning and
execution limits, human and supervisor messages, and what a run reports when it ends incomplete.

1. **Plan.** The architect assesses the requested change, decides whether it needs a
   [specification](docs/FORMAL_SPEC_DESIGN.md), and plans workstreams and dependencies.
2. **Build and test.** Conductor schedules independent workstreams in parallel. Each owner
   implements its changes, writes tests and fixes failures. Integration runs when the plan calls for it.
3. **Review.** The architect reviews the combined evidence and requests focused changes if needed.
4. **Deliver and learn.** The result includes the verdict, branch, commit, and spend.
   A retrospective records lessons for future work. Retrospectives [keep lessons in the learning store](docs/workflows.md#where-the-learnings-are-kept) and never open pull requests. [See how learning is evaluated](docs/LEARNING_EFFECTIVENESS.md).

Use **All repositories** above search to filter any run list by location. Choose **All runs** to include finished work.

You can steer a run with a message, stop it, or answer a [permission request](docs/PERMISSIONS.md).
Check [workflow inputs](docs/workflow-inputs.md) for the full set of controls.

| Build input | Default | Meaning |
| --- | --- | --- |
| `ceilingUsd` | $60 | Initial spending budget. The team requests more when it cannot fund remaining work. |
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

## Using a coding assistant

Open this checkout with your assistant and ask it to read [SKILL.md](SKILL.md) to operate
the factory. For example, “Check my local factory with `make smoke` and explain how to start
a build. Do not spend money or publish anything.” Use [AGENTS.md](AGENTS.md) when changing
the factory itself.

## Contributing

Start with [Contributing](CONTRIBUTING.md), [AGENTS.md](AGENTS.md) and the [worker development guide](workers/README.md).
Run `make validate lint` to check workflow JSON, Python, and shell syntax. Verify behavior with
a live evaluation in an isolated environment. Include the scenario and outcome in your pull
request and keep credentials, private paths, and internal execution IDs out of public reports.

For suspected vulnerabilities, [report privately](SECURITY.md).

[Report a bug or propose a feature](https://github.com/conductor-oss/conductor-software-factory/issues)

## License

[Apache License 2.0](LICENSE) · [Notices](NOTICE)
