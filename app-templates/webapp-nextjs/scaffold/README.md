# App

A web application on Next.js 15 (App Router, React 19, TypeScript strict): Server Components render the pages,
Server Actions handle the forms, route handlers under `src/app/api` serve the JSON API, SQLite (by default) or
PostgreSQL holds the data
and Conductor runs every workflow. It starts with one resource, **notes** (create, list, read, summarise), carried
through every layer:

| Layer | Where |
|---|---|
| Pages (Server Components), the shell, 404, loading and error states | `src/app` |
| Server Actions (the UI's mutations) | `src/app/notes/actions.ts` |
| JSON API (route handlers) | `src/app/api` → `src/server/http` |
| Domain (types, validation, rules; no I/O) | `src/domain` |
| Service (use cases) | `src/server/service` |
| Persistence (explicit, parameterised SQL; SQLite or PostgreSQL) | `src/server/store`, `src/server/db.ts`, schema in `migrations/` |
| Conductor client, workflows and their workers | `src/server/conductor.ts`, `workflows/`, `src/workers/` |
| UX theme (factory-ui: tokens, components) | `src/styles` (do not edit the theme's files; app styles in `src/styles/app.css`) |

## Run locally

    ./start.sh                         # installs, builds, serves: READY web http://127.0.0.1:18130/
    ./stop.sh                          # stops it

No setup: the data is in SQLite, `$DATA_DIR/app.db` (`DATA_DIR` defaults to `.run/data`), created and migrated when
the server starts. The log is `.run/web.log`. `./start.sh --help` lists every variable it reads (from the environment
or `.env`, defaults in `.env.example`):

| Variable | Default | What |
|---|---|---|
| `WEB_PORT` | 18130 | the app's port |
| `DATABASE_URL` | empty (SQLite) | `postgres://user@host:port/db` to use PostgreSQL instead |
| `DATA_DIR` | `.run/data` | where the SQLite file is kept |
| `DB_PORT` | 18432 | docker compose's host port for its PostgreSQL |
| `CONDUCTOR_SERVER_URL` | `http://localhost:8080/api` | the Conductor server |

On PostgreSQL:

    docker compose up --build          # the app on http://127.0.0.1:18130 with PostgreSQL (host port 18432)
    # or, against a PostgreSQL of your own:
    DATABASE_URL=postgres://app:${POSTGRES_PASSWORD}@127.0.0.1:18432/app ./start.sh

Workflows: `conductor server start` (a local Conductor server, or set `CONDUCTOR_SERVER_URL`), then
`npm run workflows:register` (registers workflows/*.json) and `npm run worker` (the summarize_note worker; in
compose, `docker compose --profile worker up`). For hot reload while editing, `npm run dev -- --port 18130`.

## API

- `GET /api/notes?limit=50`: `{"notes": [...]}`, newest first.
- `POST /api/notes` `{"title", "body"}`: `201` with the note and a `Location`; `400` with field errors.
- `GET /api/notes/:id`: the note, or `404`.
- `POST /api/notes/:id/summarize`: starts the `note_summary` workflow, `202 {"workflowId"}`.
- `GET /healthz` (live), `GET /readyz` (the database answers).

Every error is `{"error": {"code", "message"}}` (a validation error adds `"fields"`).

## Test

    sh scripts/check.sh                          # what CI runs: install, type-check, test, database tests, build
    npm test                                     # unit and component tests (no database, no network)
    npm run test:db                              # the store and the migrations on SQLite (a fresh DATA_DIR)
    sh scripts/with-postgres.sh npm run test:db  # the same on a throwaway PostgreSQL (never on port 5432)
    npm run e2e                                  # the Playwright smoke, against a running app (needs a browser)

## Configure

Every setting is an environment variable, listed with an example in `.env.example`. Next reads `.env` for the app;
the migrate, register and worker scripts read it too (a variable already set in the environment wins).

## Deploy

    docker build --target web -t app-web .       # the Next.js server (standalone output), port 18130
    docker build --target worker -t app-worker . # the Conductor worker

The server applies the migrations not applied yet when it starts (`npm run migrate` does it by hand).

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
