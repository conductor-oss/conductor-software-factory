# App

A web application: a React 19 + Vite + TypeScript front end (`web/`) wearing the factory-ui theme, and a FastAPI API
(`api/`) with Pydantic v2, explicit SQL on SQLite (the default) or PostgreSQL, numbered SQL migrations, RFC 9457
problem details and Conductor for any work longer than a request. The example resource is `notes`, through every
layer: table, repository, domain, route, `web/src/api.ts`, screen.

## Run locally

    ./start.sh        # installs the first time, starts the API and the front end in the background
    ./stop.sh         # stops them

`./start.sh` prints `READY api http://127.0.0.1:18171/healthz` and `READY web http://127.0.0.1:18170/`: open the
second. No setup: with no `DATABASE_URL` the data is SQLite in `$DATA_DIR/app.db` (default `.run/data`), created and
migrated on first start. Logs are in `.run/api.log` and `.run/web.log`. `./start.sh --help` lists every variable.

### Ports

| Variable | Default | What listens there |
|---|---|---|
| `WEB_PORT` | 18170 | the front end (Vite's dev server under `./start.sh`, nginx in the web container) |
| `API_PORT` | 18171 | the API; the front end sends `/api`, `/healthz` and `/readyz` to it |
| `DB_PORT` | 18432 | PostgreSQL's host port under docker compose |

Set them in the environment or in `.env` (`cp .env.example .env`): `WEB_PORT=18270 API_PORT=18271 ./start.sh`.

### PostgreSQL

Set `DATABASE_URL=postgres://user@host:port/db` and start again: the same migrations run on PostgreSQL. A
throwaway one around a command: `sh scripts/with-postgres.sh ./start.sh` (Docker, or a local `initdb`, on a free port).

### Workflows (Conductor)

A note's digest (`POST /api/v1/notes/{id}/digest`) runs as the Conductor workflow `note_digest`
(`api/workflows/`). With `CONDUCTOR_SERVER_URL` set (a local server: `conductor server start`), `./start.sh` registers
the workflows and starts the worker (`.run/worker.log`); without it the app runs and a digest answers 503.

## Docker

    docker compose up --build      # PostgreSQL, the API and the front end; open http://127.0.0.1:18170/
    docker compose down -v

Each part has a multi-stage image that runs as a user with no privileges: `api/Dockerfile` (the API, migrating on
start) and `web/Dockerfile` (the build served by nginx, which sends `/api` to the API).

## Layout

- `web/src/main.tsx`: the entry; the theme's `tokens.css` and `components.css` load first, `app.css` after
- `web/src/App.tsx`: the first screen, built from the theme's components (`web/src/styles/components`)
- `web/src/api.ts`: the only place the front end calls the API (problem details become `ApiError`)
- `web/src/styles/`: the factory-ui theme (do not edit `tokens.css` or `components.css`; app tokens go in `app.css`)
- `api/src/app/api/`: routes and request/response models (HTTP only)
- `api/src/app/domain/`: the rules (no HTTP, no SQL)
- `api/src/app/persistence/`: repositories, the only place with SQL
- `api/src/app/db.py`: SQLite or PostgreSQL behind one small interface (`%s` placeholders, bound parameters)
- `api/src/app/migrations/`: `001_init.sql`, `002_...`: the only way the schema changes, applied when the API starts
- `api/src/app/workflow/`: the Conductor client, the worker and the workflow registration
- `api/workflows/`: Conductor workflow and task definitions

## Test

    sh scripts/check.sh

The API: ruff, mypy (strict), every test on SQLite, the repository tests again on a throwaway PostgreSQL
(`scripts/with-postgres.sh`), the wheel. The front end: `tsc`, `vite build`, `vitest`.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`: `WEB_PORT`, `API_PORT`,
`DB_PORT`, `HOST`, `DATABASE_URL`, `DATA_DIR`, `CONDUCTOR_SERVER_URL` (and `CONDUCTOR_AUTH_KEY` /
`CONDUCTOR_AUTH_SECRET`), `LOG_LEVEL`.

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
