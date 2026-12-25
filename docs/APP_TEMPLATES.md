# App templates

An app template is what every app of one kind is built on and must keep to: its scaffolding, its design language,
its dependency stack and its rules. A person chooses one when a project starts (**Template** on the build and product
forms, or the `template` input of the `swarm` and `product` workflows). An enterprise keeps its own templates, so its
apps all look alike, run on the stacks it supports and use the services it approves.

## The templates

| App type | Template | What it is built on |
|---|---|---|
| Generic library / console program | `library-console` | Importable API and a command that accepts arguments or stdin. The default example runs with Python 3 alone; no Docker, UI theme, database or design documents are needed. |
| Mobile app (iOS, Android, web) | `mobile-flutter` | Flutter, provider for state, repositories over `http`, the fluid theme; `start.sh` serves the web build |
| Website | `website-vite` | Static HTML pages built by Vite from the UX theme's sections and page blueprints, no front-end framework |
| Web app: React + Node | `webapp-react-fastify` | React + Vite, Fastify, SQLite (`node:sqlite`) by default or PostgreSQL through `pg`, SQL migrations on both, Conductor |
| Web app: React + Java | `webapp-react-springboot` | React 19 + Vite in TypeScript, Spring Boot 4.1 (MVC) API in Java 21, OpenAPI first, SQLite by default and PostgreSQL by `DATABASE_URL` through JdbcClient + Flyway, Actuator probes, nginx image for the front end, Conductor workers |
| Web app: React + Python | `webapp-react-fastapi` | React 19 + Vite + TypeScript in `web/`, FastAPI in `api/` with Pydantic v2, explicit SQL on SQLite (default) or PostgreSQL through psycopg 3, numbered SQL migrations on both, problem+json, ruff + mypy strict, Conductor |
| Web app: React + Go | `webapp-react-go` | React 19 + Vite + TypeScript in `web/`, a Go 1.25 standard-library API in `api/` (OpenAPI first, problem+json, slog), SQLite by default or PostgreSQL through database/sql with embedded numbered migrations, Conductor over REST |
| Web app: Next.js | `webapp-nextjs` | Next.js 15 App Router, React 19 Server Components and Server Actions, SQLite by default or PostgreSQL through `pg`, numbered SQL migrations on both, Conductor |
| Web app: SvelteKit | `webapp-sveltekit` | SvelteKit 2 with Svelte 5 runes, adapter-node, form actions with progressive enhancement, SQLite by default or `pg`, Conductor |
| Web app: Nuxt | `webapp-nuxt` | Nuxt 4, Vue 3 composition API, server routes on h3 with SQLite by default or `pg`, Pinia allowed for shared state, Conductor |
| Web app: Django | `webapp-django` | Django 5.2 server-rendered with templates and CSRF, SQLite by default or PostgreSQL through psycopg 3, Django migrations, whitenoise, gunicorn, Conductor |
| Front end only | `frontend-react-vite` | React 19 + Vite, React Router data router, TanStack Query, a typed client against `api/openapi.yaml`, MSW in tests |
| API: REST, Java | `api-rest-springboot` | Java 21, Spring Boot 4.1 (MVC), OpenAPI first, SQLite by default or PostgreSQL by `DATABASE_URL` through JdbcClient + Flyway (a migration folder per database), Actuator probes, Conductor workers |
| API: REST, Go | `api-rest-go` | Go 1.25 standard library routing, OpenAPI first, SQLite (pure Go) by default or PostgreSQL through database/sql + pgx, embedded numbered migrations, slog, Conductor over REST |
| API: REST, Python | `api-rest-fastapi` | FastAPI, Pydantic v2, SQLite by default or psycopg 3 with explicit SQL, numbered SQL migrations, problem+json, ruff + mypy strict, Conductor |
| API: REST, Python | `api-rest-flask` | Flask 3 app factory with blueprints, Pydantic validation, SQLite by default or psycopg 3, numbered SQL migrations, gunicorn, Conductor |
| API: REST, TypeScript | `api-rest-fastify` | Fastify 5, TypeBox schemas that generate the OpenAPI document, SQLite by default or `pg`, numbered SQL migrations, pino, Conductor |
| API: REST, TypeScript | `api-rest-nestjs` | NestJS 11 modules, class-validator DTOs, SQLite by default or Kysely on `pg` with Kysely migrations, Terminus health, Swagger, Conductor |
| API: gRPC | `api-grpc-go` | Go, protobuf first with pinned generators, health and reflection, an HTTP health endpoint, SQLite by default or PostgreSQL, Conductor |
| API: MCP | `api-mcp-python` | Python, the official MCP SDK, uv, httpx, Conductor for long work |
| Data pipeline | `data-pipeline-python` | Python 3.12, Polars, DuckDB over Parquet, Pandera contracts at every stage, idempotent date partitions, a run manifest, Conductor orchestration |
| ML pipeline | `ml-pipeline-python` | Python 3.12, Polars, scikit-learn (PyTorch optional), MLflow tracking and registry, an evaluation gate as a Conductor `SWITCH`, model cards |
| Distributed system (a database, cache, queue) | `distributed-go` | Go, its own storage engine behind an interface, a written consistency model, Raft when it replicates, fault-injection tests |
| Library | `library-python`, `library-typescript` | A typed package, semantic versions and a changelog, nothing done at import |
| Server authentication library | `auth-go`, `auth-python`, `auth-java`, `auth-typescript` | [Auth0 / OIDC browser login and scoped API keys](APP_AUTH.md); also available as an opt-in package for an existing backend |
| Agent harness | `agent-harness-conductor` | Conductor workflows drive the agent: the loop is a `DO_WHILE`, model calls are `LLM_CHAT_COMPLETE`, MCP is `LIST_MCP_TOOLS`/`CALL_MCP_TOOL`, plain APIs are `HTTP`, the model's tool calls run side by side in a `FORK_JOIN_DYNAMIC`; Python workers only for integrations and bookkeeping; business rules as decision tables |

Every service template carries one small resource (`notes`) through every layer (transport, domain, persistence with
explicit SQL, a numbered migration), a Conductor workflow with its worker, problem+json errors, health and readiness,
tests for the domain, the HTTP layer and the database (on SQLite, and on PostgreSQL under `scripts/with-postgres.sh`,
which never binds 5432), a multi-stage non-root Dockerfile and CI running `scripts/check.sh`. Every template but the
libraries keeps the launch contract (docs/APP_LAUNCH.md): `./start.sh` and `./stop.sh`, SQLite by default with no setup,
ports by variable from 18000-19999, and docker compose for the apps of several parts; each was proven by making a project
from it and running `app-launch`, `app-starts` (with the theme rendered in the browser), its own `scripts/check.sh` and
its Docker images. These launch and packaging checks verify the starter. Projects may remove its scripts and container
files, and their build acceptance follows the requested functionality. The pipelines carry one small dataset through every stage instead.
Every user interface wears the UX theme and starts its screens from the theme's page blueprints (docs/UX_THEMES.md).

Workflows, background jobs, retries and schedules are Conductor workflows in every template that has them; an
in-process queue or cron library is forbidden.

## What a template holds

`app-templates/<id>/`:

- **`template.json`**:
  - `type`: one of mobile, website, webapp, frontend, api, pipeline, distributed, library, agent;
  - `stack`: the languages, frameworks and tools, in words;
  - `ux`: the UX theme it wears by default, and where the theme's files go in the app;
  - `dependencies`: per role (database, workflows and state, HTTP server, UI state, styling, tests, ...), what fills
    the role and which libraries are forbidden for it;
  - `requiredDependencies`: libraries the app must have;
  - `layout`: the folders and files that must exist, each with what it holds;
  - `rules`: what the app must do (API shape, errors, health, migrations, logging, accessibility, ...);
  - `checks`: commands the app's checks must keep (each template has `sh scripts/check.sh`, which CI runs too);
  - `generate`: offline generator commands for what cannot ship as files (`flutter create` for a Flutter app's
    `ios/` and `android/`);
  - `packs`: the platform packs it needs (docs/STACKS.md).
- **`scaffold/`**: the app's starting files: the layout, a working example of each part (a route, a test, a
  migration, a Conductor client), `README.md`, `.env.example`, `.gitignore`, `scripts/check.sh` and a CI workflow.

A template with a user interface names its default UX theme in `ux.design` (web apps `factory-ui`, websites
`editorial`, mobile apps `fluid`); the themes live in `ux-themes/` (docs/UX_THEMES.md), and a theme chosen when the
project starts replaces the template's.

The defaults demonstrate three different ways to use a project: **Field Atlas** is an illustrated website with a
walk and a downloadable field card; **Field Notes** is a web notebook for creating and finding entries; **Pocket
Journal** is a touch-first phone journal with a full-screen editor and on-device storage. None of these journeys
requires a Conductor server. The standalone React notebook uses browser storage unless an API is configured.

| Generated project | Default screenshot | Alternate theme screenshot |
|---|---|---|
| Field Atlas | [Editorial](images/scaffolds/field-atlas.png) | [Atelier](images/scaffolds/field-atlas-atelier.png) |
| Field Notes | [Factory UI](images/scaffolds/field-notes.png) | [Noir](images/scaffolds/field-notes-noir.png) |
| Pocket Journal | [Fluid on the iPhone simulator](images/scaffolds/pocket-journal-ios.png) | [Warm at phone width](images/scaffolds/pocket-journal-warm.png) |

To review a change, generate a disposable project with the chosen theme and run its `./start.sh`. From the factory,
run `node scripts/review_scaffold_ui.mjs TEMPLATE LOCAL_URL SCREENSHOT_DIR` with the printed web URL. The script
captures desktop and phone layouts and exercises the primary action on the phone viewport, including persistence
or the actual download. It writes real notes: never point it at a shared notebook. It needs Playwright with Chromium;
set `PLAYWRIGHT_MODULE` to an installed Playwright module or `CHROME_CHANNEL=chrome` to use installed Chrome.

Every template also carries five common rules: keep the layout; use the dependency stack; configuration from the
environment, listed in `.env.example`, with no secret in the code; a README that says how to run, test and configure
the app; and keep the template's checks green.

## How a run keeps to it

A template belongs to a **new project** only: a folder with no code yet (empty, or holding only a product hand-over,
docs and the like). Everything below that writes into the tree happens only then.

- **Setup** (`swarm_setup`) writes the template's rules into a new project:
  - `.app-template/`: the manifest with its content hash (`digest`) and `RULES.md`; the UX theme as `.ux-theme/`;
  - a section of the app's `AGENTS.md` (and a `CLAUDE.md` pointing to it), which every agent of every backend reads;
  - the template's checks in `.cc/checks.json`.
- **The scaffold** (`scaffold_project`, at the end of setup, no model) makes the project before any agent works. It
  runs in the FIRST run on a new project, whatever its kind: build or product. A product run's hand-over
  therefore carries the starter project, and every later run builds on it. Only the build workflow had this step once,
  and a product run was excluded: product 24ff9375 was started on `webapp-nextjs` with `noir`, and its build made a
  React and Vite app with 15 lines of its own CSS (UI template RCA, 2026-11-30). The scaffold:
  1. lays down the scaffold and the theme's files where the template's `ux` says (never overwriting a file, so a
     retry finishes what an interrupted one began), and runs the template's generators (`flutter create`);
  2. names it after its folder: the root `package.json` name, the Go module path and its imports (then `gofmt`), the
     README's title. Python and Dart package names stay, because imports use them;
  3. runs the template's own check once (`sh scripts/check.sh`, under the progress rule only): it installs and locks
     the dependencies, lints, type-checks, tests (the database tests under `scripts/with-postgres.sh`) and builds;
  4. records the result in `.app-template/scaffold.json` and says it in the app's `AGENTS.md` section, then commits
     everything as one commit, "Scaffold <template> for <project>";
  5. records the check's pass on that commit's tree (`measure_plan.checkpoint`), so the `baseline` measurement keeps
     it instead of running it again (rule 3, docs/MEASUREMENT.md).

  A check that fails does not fail the run: the scaffold is committed and the lead is told to make that check pass
  first. The step's output (`scaffolded`, `commit`, `checkGreen`, each check with its seconds and output tail) is on
  the run's execution.
- **The prompts** of the lead's plan and kickoff, the product team and QA include the template; after a scaffold, the
  plan and kickoff are also told the project is scaffolded, installed, built and committed, so no item sets it up,
  initialises, installs or re-creates it, and every feature follows the example resource's layers.
- **Every measurement** runs `template-conforms`, a harness check. It fails, naming each problem, while:
  - a layout path is missing;
  - a forbidden dependency is named in any `package.json`, `pyproject.toml`, `requirements*.txt`, `pom.xml`,
    `build.gradle`, `go.mod`, `pubspec.yaml` or `Cargo.toml`;
  - a required dependency is absent;
  - a template check was removed or changed;
  - the app uses a colour outside its design system, or lacks a token of it (the same rules as
    `design-matches-product`).
- **A product run** writes only `.app-template/` and the `AGENTS.md` section: its mocks use the template's design,
  and the build that follows lays down the scaffold.
- **Existing code is never changed** (the operator's rule, 2026-11-28). The console's launch form asks
  `GET /api/repo-state?path=` and shows no Template or UX theme field for a folder that holds code, for a GitHub link
  or for a run that continues another; it says instead what the project keeps. Setup writes nothing into such a tree:
  it only reads the template and theme it already carries, for the prompts and for `template-conforms`, and the
  scaffold step does nothing. An app built on an older version of a template keeps that version. A template or theme
  that reaches setup for existing code anyway is refused, by the console and again by setup.

## An enterprise's own templates

`APP_TEMPLATES_DIRS` in `.env` names folders of templates (several, separated by `:`), for example a checkout of the
enterprise's templates repository. They are read before the bundled ones: a template with the same id replaces the
bundled one (themes come from `UX_THEMES_DIRS`, docs/UX_THEMES.md). A new
template is a folder with a `template.json` and a `scaffold/`; it appears on the forms when the console starts.
