# Conductor Software Factory

Describe what you want built. A swarm of coding agents plans it, writes acceptance checks, builds it
in parallel, proves it, and hands you a branch or a pull request.

- **Any size:** a bug fix, a feature, or a whole program from an empty directory.
- **From a GitHub link:** an issue, a pull request (including its failing CI), or a repository.
- **Durable:** every run is a [Conductor](https://conductor-oss.org) workflow, so you can watch it, retry
  it from the step that failed, or continue it later.
- **Your choice of models:** Claude, OpenAI Codex or Google Antigravity, chosen per role (planner, builder,
  reviewer), with the accounts you already have.

```text
your request ──▶ plan + acceptance checks ──▶ agents build in parallel ──▶ checks pass ──▶ branch / pull request
```

---

## Quick start

### 1. Install the prerequisites

| You need | Why | Install (macOS) |
|---|---|---|
| [`uv`](https://docs.astral.sh/uv/) | Creates the Python 3.13 environments | `brew install uv` |
| Java 21+ | Runs the local Conductor server | `brew install openjdk@21` |
| Node.js + the `conductor` CLI | Starts the server and registers workflows | `npm install -g @conductor-oss/conductor-cli` |
| `jq` | Used by the setup scripts | `brew install jq` |
| `make`, `git`, `curl` | Build tools for the launcher | Install the Xcode Command Line Tools (`xcode-select --install`) if missing. |
| One agent backend, signed in | The agents run on it | Claude: `claude login` (or `ANTHROPIC_API_KEY`) |
| `gh`, signed in (optional) | GitHub links, pull requests, reviews | `brew install gh && gh auth login` |

Codex (`codex login` or `OPENAI_API_KEY`) and Antigravity (`GEMINI_API_KEY`, or `gcloud auth
application-default login` for Vertex AI) work too. Run
`make auth` at any time to see which credential each backend will use.

### 2. Start the factory

```bash
git clone https://github.com/conductor-oss/conductor-software-factory.git
cd conductor-software-factory
./run.sh
```

`run.sh` prepares both Python environments, opens the local SQLite database, starts local Conductor if needed,
registers the workflows, and starts **both** the console and your hostname-pinned workers.
Leave that terminal running. Ctrl-C stops the console and workers it launched. Conductor stays running.

**Your factory home is `~/.csf/`.** The launcher creates it on first use. To configure the factory,
edit `~/.csf/.env` using [the example](.env.example). Export `CSF_HOME` before launch to
choose another absolute directory. See [home and migration](docs/workers.md#factory-home)
for existing installations.

**Factory storage defaults to SQLite** at `~/.csf/factory.sqlite3`. Python includes SQLite.
For multiple machines, use [shared PostgreSQL](docs/workers.md#shared-postgres).

**Upgrading from the previous local PostgreSQL default?** Set `FACTORY_STORAGE=postgres` in
`.env` before starting to keep using `software_factory`. Existing `FACTORY_PG_DSN` and
`SWARM_BLACKBOARD_PG_DSN` settings still select PostgreSQL automatically. Switching backends
does not move or delete data. `CONDUCTOR_BACKEND` controls the workflow server separately.

### 3. Open the console

Open <http://localhost:8750> to start on the dashboard as the local administrator.
The console accepts only loopback requests with a matching Host and requires the same Origin for browser writes.
Anyone able to connect locally can operate this factory. Use a trusted, single-user machine and keep
the console and Conductor API off shared networks and reverse proxies.

Use **Settings → User settings → Agent access** to issue and revoke [A2A keys](docs/A2A.md).
The local operator owns browser launches and steering messages across restarts.

**Starting services separately?** Use only the row you need. Worker-only hosts connect to an already
registered Conductor server; set `CONDUCTOR_SERVER_URL` and `FACTORY_PG_DSN` to the same services as the console.

| Command | What starts |
|---|---|
| `./start_workers.sh` | Workers only, on your laptop's hostname domain. Don't start a second copy alongside `run.sh`. |
| `make console` | Console only, on localhost:8750. |

The console's own Claude features (answering questions about a run, routing your messages to the right agent,
titling runs) call the Anthropic API, so they need `ANTHROPIC_API_KEY` or an Anthropic SDK sign-in; the
workers' Claude Code login does not cover them, and this usage is billed to the API. Without either, the
console says so at startup and on **Settings**, the run page explains why it cannot answer, and messages
still reach the whole team.

### 4. Run your first request

Press **New run** and fill in:

- **Repo path:** an absolute path to a git repository, or to an empty directory for a new project.
- **What to build:** what should exist when the run is done, and how to tell it works. For example:

  > A word-count command-line tool in Python, standard library only: `wc.py [FILE...]` prints the
  > line, word and character counts of each file and a total, reads stdin with no files, and exits 1
  > with a message on a missing file. Include tests.

Or paste a GitHub issue, pull request or repository link instead.

Press **Start run**. The run page shows the plan, the agents working now, each item's progress, the
acceptance checks, and the spend. A small request like the one above finishes in a few minutes for a
few dollars.

### 5. Take the result

The run works in its own clone, on a branch of its own. Your checkout, its branch and your uncommitted
changes are never touched. When it finishes, the result card offers:

- **Open pull request** pushes the branch and opens a pull request (needs a GitHub remote).
- **Merge into &lt;branch&gt;** merges locally, for a repository without a remote.
- Both leave the factory's own files (`.cc/`, `.conductor-code/`) out; a follow-up run brings them back.
- **Continue this work** starts a follow-up run that builds on what was delivered.
- **Run QA** tests the branch; a QA run's **Fix N defects** starts the build that fixes what it found.
- Each run's page shows its chain, product → build → QA → fix, with what is still waiting on a build or a QA run.
- **Retry** and **Start over** are offered for a run that didn't finish.

From a GitHub link, the pull request is opened for you and marked ready once the repository's CI
passes; if CI fails, a follow-up run fixes it.

---

## Other ways to use it

**From the command line:** use the [domain-pinned start example](docs/quickstart.md#run-a-request), then `conductor workflow get-execution <workflowId> -c` for status and output. A start without a task domain won't reach the laptop workers.

**Review a pull request.** A clean review posts `LGTM` and approves; otherwise it posts concrete
change requests:

```bash
make pr-review REPO=owner/name PR=7
```

**From an A2A client.** Discover and invoke the build, QA, product, deploy, chores and review agents. See [A2A access](docs/A2A.md).

**From an AI assistant.** [`SKILL.md`](SKILL.md) tells an assistant such as Claude Code how to start
and follow runs.

**From your phone, by WhatsApp.** Ask about a run, steer it, start one, decide a permission request and
hear when a run ends. [docs/WHATSAPP.md](docs/WHATSAPP.md) has the setup.

## Settings worth knowing

| Setting | Default | What it does |
|---|---|---|
| Spend ceiling (`ceilingUsd`) | $60 | The run stops when its spend reaches this. |
| Max rounds (`maxRounds`) | 8 | Build-and-check rounds before the run stops. |
| Round size (`maxWidth`) | 10 | How many repair items the harness hands out in a round. It does not limit how many run at once: a round's fork is as wide as its items, bounded by the budget and the workers' sessions. |
| Spec (`specs`) | auto | `tla`, `openspec` or `none`; auto lets the lead architect decide. |
| Models | bundled `standard` profile | **Settings → Models** in the console picks the backend and model per role. |

Every input and default is in [`docs/workflow-inputs.md`](docs/workflow-inputs.md). Environment
settings (server URL, credentials, worker tuning) are documented in [`.env.example`](.env.example).
Add the settings you need to `~/.csf/.env`, which `./run.sh` loads.

## How it works

1. **Plan.** A lead architect reads the request and writes the architecture, the acceptance checks
   (scripts in `.cc/checks/` that prove the request is met) and the work items. A large request gets a
   design team. The lead splits the system and architects design the parts in parallel. The plan records
   the user task, what a good result looks like and which visible states change.
2. **Build.** Every item with nothing to wait for starts at once. Agents share one clone and coordinate
   on a board. Agents inspect the outcome in context and give the architect the evidence.
3. **Prove.** The round measures the committed tree. For visual work the browser smoke also captures
   [the rendered result](docs/MEASUREMENT.md#reviewing-the-user-experience). The architect reviews
   the experience, fixes concrete problems or assigns a specific correction, and checks the result.
   Optional verifiers then try to break it.
4. **Learn.** When a run ends, however it ends, a retrospective records what it learned about your
   repository, your machine, the language and the process. Later runs select lessons for each assignment
   and role. Release evals compare what agents deliver with and without that advice. Each item starts on
   the cheapest model tier that has worked for that kind of work in your repository, and moves up a tier
   when an attempt is not accepted. [Learning evals and measured results](docs/LEARNING_EFFECTIVENESS.md)

People steer by message from the console; nothing waits on a person except a permission request the
policy can't settle ([`docs/PERMISSIONS.md`](docs/PERMISSIONS.md)). There are no time limits: work runs
until it finishes, someone stops it, or it reaches its spend ceiling.

## Troubleshooting

| Symptom | Fix |
|---|---|
| A run sits at its first step | The workers aren't running: start `./run.sh` (or `make workers`). |
| Where the workers' log is | `~/.csf/logs/workers.log` (`WORKER_LOG_FILE`). It rolls over at 1 GB (`WORKER_LOG_MAX_MB`), keeping three older files, `workers.log.1` the newest (`WORKER_LOG_KEEP`). |
| "workflow not found" | Register the definitions: `make register`. |
| An agent step fails on credentials or a model | `make auth` shows each backend's credential; check **Settings → Models** names a model your account can use. |
| Conductor reports `SQLITE_BUSY` on a wide run | Set `CONDUCTOR_BACKEND=postgres` in `.env` and rerun `./run.sh` (needs Docker). |
| A remote or secured Conductor server | Set `CONDUCTOR_SERVER_URL`, and `CONDUCTOR_AUTH_KEY` with `CONDUCTOR_AUTH_SECRET`, before `./run.sh`. |

## Documentation

| Doc | Covers |
|---|---|
| [Quickstart](docs/quickstart.md) | The steps above, in more detail. |
| [Workflows](docs/workflows.md) | The swarm's phases, the console, shipping a run, pull request review. |
| [Workflow inputs](docs/workflow-inputs.md) | Every input with its default. |
| [Work from a link](docs/WORK_FROM_LINK.md) | GitHub issues, pull requests and repositories. |
| [Specs](docs/FORMAL_SPEC_DESIGN.md) | TLA+, OpenSpec, or none. |
| [Measurement](docs/MEASUREMENT.md) | How a round is proven: which checks run, are kept or carried, the model-checked rules, and how to prove a change to them. |
| [Platform packs](docs/STACKS.md) | Languages, toolchains, browsers and devices. |
| [App templates](docs/APP_TEMPLATES.md) | What an app is built on and must keep to, chosen when a project starts: scaffolding, design language, dependency stack and rules, for mobile apps, websites, web apps, APIs, distributed systems and libraries. |
| [Starting an app](docs/APP_LAUNCH.md) | Launch scripts, local storage, ports and container packaging supplied by app scaffolds |
| [UX themes](docs/UX_THEMES.md) | The design systems apps are built in, in `ux-themes/`: Precision, Editorial, Fluid, Warm, Material 3 and Factory UI, each with tokens, components, interactions and motion for the web, React and Flutter, chosen when a project starts. |
| [Permission requests](docs/PERMISSIONS.md) | What waits for an approver, and how one decides. |
| [WhatsApp](docs/WHATSAPP.md) | Texting the factory: setup, what you can write, who hears about a run. |
| [QA](docs/QA.md) | The dedicated QA workflow: a test team for existing code, its six suites, its report. |
| [Deploy](docs/DEPLOY.md) | Deploys any finished build to Google Cloud Run as a fixed sequence: packaged by recipe, a new revision health-checked before it takes traffic, watched after, and rolled back if it does not hold. |
| [Chores](docs/CHORES.md) | Run a repository command, select a day-to-day tool, or describe a custom task. |
| [Review](docs/REVIEW.md) | Reviews a pull request: a reviewer agent drafts one review (LGTM, or the changes the author must make, each on its line), with your notes as its focus. Nothing is posted on GitHub until a person decides on the review's page. |
| [Product](docs/PRODUCT.md) | A product team: from "a CRM" it decides who it is for, sets a bar, sketches the experience and hands over a `product/` folder and a roadmap. It builds and tests nothing. |
| [Models and profiles](docs/model-profiles.md) | Backends and models per role, prices. |
| [Prompt templates](docs/templates.md) | The built-in prompts and how a repository replaces them. |
| [Worker reference](docs/CODING_AGENT_WORKER.md) | The agent worker: backends, sandbox, guardrails. |
| [Supervisor](docs/SUPERVISOR.md) | A model that looks over every run in flight on a schedule (from every minute), nudges a run that is stuck or off its plan, and sends updates over iMessage and Slack. Its model and instructions can be changed at any time. |
| [Worker machines](docs/workers.md) | One central Conductor, workers on any machine: worker domains, each run pinned to one machine, the console on its own machine, the shared Postgres, and the service setup with no domains. |
| [Workers](workers/README.md) | Running and splitting the workers; code layout. |
| [AGENTS.md](AGENTS.md) | Rules for anyone, person or agent, changing this repository. |

## Development

```bash
make test       # unit tests
make test-pg    # the same tests with the Postgres paths on (needs a local Postgres)
make ci         # JSON validation, lint and tests
make register   # after changing a workflow or task definition
```

Workers reload themselves when `workers/**` changes. The console reads its page once at start, so
restart `make console` after changing `console/console.html`.

## License

[Apache 2.0](LICENSE)
