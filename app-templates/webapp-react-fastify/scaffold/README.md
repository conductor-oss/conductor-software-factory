# App

A web application: React front end (`web/`), Fastify API (`server/`), SQLite by default or PostgreSQL, Conductor
for optional workflows. The notebook can save and reopen notes without Conductor; service diagnostics are a
secondary disclosure, not the landing page.

## Run locally

    ./start.sh          # installs what is missing, starts the API and the front end, prints READY <part> <url>
    ./stop.sh           # stops them

`./start.sh` starts the API on `API_PORT` (default 18100) and the front end (Vite) on `WEB_PORT` (default 18120),
which sends `/api` to the API. Logs are in `.run/<part>.log`. The data is in SQLite, `$DATA_DIR/app.db` (default
`.run/data`), created and migrated on first start: nothing to set up. `./start.sh --help` lists every variable; set
them in the environment or in `.env` (see `.env.example`).

Workflows run on Conductor: `conductor server start` (the Conductor CLI), or set `CONDUCTOR_SERVER_URL`; then
`npm run workflows:register`.

## PostgreSQL

Set `DATABASE_URL=postgres://...` and the app uses PostgreSQL instead; the same numbered migrations in
`server/migrations` run on both. Or run everything in containers:

    docker compose up --build    # PostgreSQL (host port DB_PORT, 18432), the API (API_PORT) and the front end (WEB_PORT)

## Test

    sh scripts/check.sh          # what CI runs: install, build, tests on SQLite, the database test on PostgreSQL

`scripts/with-postgres.sh <command>` runs a command against a throwaway PostgreSQL (local, or Docker) on a free port
between 18400 and 18999.

## Configure

Every setting is an environment variable, listed in `.env.example`.

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
