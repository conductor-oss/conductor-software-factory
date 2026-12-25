# App

A web application on SvelteKit 3 and Svelte 5 (runes) with adapter-node: load functions read the data on the
server, form actions handle the forms (they work before JavaScript loads, and `{@attach enhance()}` improves them),
`+server.ts` endpoints under `src/routes/api` serve the JSON API, SQLite holds the data (PostgreSQL when
`DATABASE_URL` names one) and Conductor runs every workflow. It starts with one resource, **notes** (create, list, read, summarise), carried through every layer:

| Layer | Where |
|---|---|
| Pages, the shell, the 404 and error page, the loading state | `src/routes` (`+layout.svelte`, `+error.svelte`) |
| Load functions and form actions | `src/routes/**/+page.server.ts` |
| JSON API (endpoints) | `src/routes/api/**/+server.ts` → `src/lib/server/http` |
| Domain (types, validation, rules; no I/O) | `src/lib/domain` |
| Service (use cases) | `src/lib/server/service` |
| Persistence (explicit, parameterised SQL on SQLite or PostgreSQL) | `src/lib/server/store`, `src/lib/server/db.ts`, schema in `migrations/` |
| Conductor client, workflows and their workers | `src/lib/server/conductor.ts`, `workflows/`, `src/workers/` |
| UI components (thin wrappers over the theme's `ui-*` classes) | `src/lib/ui` |
| UX theme (factory-ui: tokens, components) | `src/lib/styles` (do not edit the theme's files; app styles in `src/lib/styles/app.css`) |

## Run locally

    ./start.sh          # installs what is missing, starts the app in the background: READY web http://127.0.0.1:18150/
    ./stop.sh           # stops it
    ./start.sh --help   # every variable it reads

No setup: with no `DATABASE_URL` the data is in SQLite, `$DATA_DIR/app.db` (`DATA_DIR` defaults to `.run/data`),
created and migrated when the app first starts. The app's log is `.run/web.log`.

The port is `WEB_PORT` (default 18150); set it in the environment or in `.env` (`cp .env.example .env`):
`WEB_PORT=18151 ./start.sh`. `npm run dev` uses the same variable.

Workflows: run a Conductor server (`conductor server start`, or set `CONDUCTOR_SERVER_URL`), then

    npm run workflows:register         # registers workflows/*.json on Conductor
    npm run worker                     # the summarize_note worker, in another terminal

### On PostgreSQL

    docker compose up --build          # the web app, the worker and PostgreSQL 16: http://127.0.0.1:18150/

Compose maps PostgreSQL to host port `DB_PORT` (default 18432) and the app to `WEB_PORT`. To run `./start.sh`
against a PostgreSQL of your own, set `DATABASE_URL=postgres://user@host:port/db`; the migrations run when
the app starts (or by hand: `npm run migrate`).

## API

- `GET /api/notes?limit=50`: `{"notes": [...]}`, newest first.
- `POST /api/notes` `{"title", "body"}`: `201` with the note and a `Location`; `400` with field errors.
- `GET /api/notes/:id`: the note, or `404`.
- `POST /api/notes/:id/summarize`: starts the `note_summary` workflow, `202 {"workflowId"}`.
- `GET /healthz` (live), `GET /readyz` (the database answers).

Every error is `{"error": {"code", "message"}}` (a validation error adds `"fields"`).

## Test

    sh scripts/check.sh                          # what CI runs: install, svelte-check, test, database tests, build
    npm test                                     # unit and component tests (no database, no network)
    npm run test:db                              # the store and the migrations on a fresh SQLite file
    sh scripts/with-postgres.sh npm run test:db  # the same on a throwaway PostgreSQL (local, or Docker; never port 5432)

## Configure

Every setting is an environment variable, listed with an example in `.env.example`. The app, the scripts and the
worker read `.env` when it exists (a variable already set in the environment wins). In production set `ORIGIN` to
the app's public URL: adapter-node checks form posts against it.

## Deploy

    docker build --target web -t app-web .       # the SvelteKit server (`node build`), port 18150 in the container
    docker build --target worker -t app-worker . # the Conductor worker

Both run as a non-root user. The web server applies the migrations not applied yet when it starts (`DATABASE_URL`).

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
