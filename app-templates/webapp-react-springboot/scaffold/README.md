# App

A web application: a React 19 front end in TypeScript (`web/`, Vite) and a Spring Boot 4 REST API in Java 21 (`api/`),
SQLite by default and PostgreSQL by `DATABASE_URL`, Conductor for workflows. The front end wears the app's UX theme
(`web/src/styles`); the API is described in `api/openapi.yaml`, and its errors are RFC 9457 problems.

The example resource is `notes`, through every layer: the notes screen (`web/src/App.tsx`) calls the API through
`web/src/api.ts`; `POST /api/v1/notes` stores a note and starts the `notes_indexing` workflow, whose
`notes_count_words` worker (in the API) counts the note's words and stores the count.

| Part | Where | Holds |
|---|---|---|
| Front end | `web/src` | `App.tsx` (the screen), `api.ts` (the only place that calls the API), `styles/` (the theme's tokens and components, then `app.css`) |
| API: transport | `api/src/main/java/com/example/app/api` | controllers and the problem-details advice |
| API: domain | `.../domain` | the rules (`NoteService`) and the ports it needs (`NoteStore`, `Workflows`) |
| API: persistence | `.../persistence` | the database choice (`Database`), SQL over JdbcClient; the schema is `api/src/main/resources/db/migration/{sqlite,postgresql}` |
| API: workflows | `.../workflow`, `workflows/` | the Conductor client, the workers, the definitions |

## Run locally

    ./start.sh          # builds the API, installs the front end the first time; prints READY api ... and READY web ...
    open http://127.0.0.1:18200
    ./stop.sh           # stops both

No setup: with no `DATABASE_URL` the data is in SQLite, `$DATA_DIR/app.db` (default `.run/data`), created and
migrated on first start. In development Vite serves the front end on `WEB_PORT` and proxies `/api` to the API on
`API_PORT`. The logs are `.run/api.log` and `.run/web.log`. `./start.sh --help` lists every variable it reads.

| Variable | Default | What |
|---|---|---|
| `WEB_PORT` | 18200 | the front end |
| `API_PORT` | 18201 | the API |
| `DATA_DIR` | `.run/data` | where the SQLite database lives |
| `DATABASE_URL` | empty (SQLite) | `postgres://user@host:port/db` to use PostgreSQL |
| `DB_PORT` | 18432 | PostgreSQL's host port under docker compose |
| `CONDUCTOR_SERVER_URL` | empty | the Conductor API, e.g. `http://localhost:8080/api` for `conductor server start` |

Set them in the environment or in `.env` (copy `.env.example`).

### Workflows

Without `CONDUCTOR_SERVER_URL` the app runs and stores notes, but starts no workflow (the API's log says so) and its
workers do not poll, so a note's word count is not shown. With a Conductor server:

    conductor server start              # a local Conductor server
    export CONDUCTOR_SERVER_URL=http://localhost:8080/api
    sh scripts/register.sh              # registers workflows/ on CONDUCTOR_SERVER_URL
    ./start.sh

### PostgreSQL and Docker

    DATABASE_URL=postgres://app:${POSTGRES_PASSWORD}@127.0.0.1:18432/app ./start.sh     # any PostgreSQL 16
    docker compose up --build           # front end (nginx), API and PostgreSQL 16 on WEB_PORT, API_PORT, DB_PORT

Flyway applies `db/migration/postgresql` there and `db/migration/sqlite` on SQLite: the same versions, each in its
dialect. A schema change is a new `V<n>__name.sql` in both folders. Each part has its own multi-stage, non-root
image: `api/Dockerfile` (a JRE) and `web/Dockerfile` (nginx on an unprivileged port, proxying `/api` to the API).

## Test

    sh scripts/check.sh                 # the API's tests and package, the front end's types, tests and build (what CI runs)
    (cd web && npm test)                # the front end's tests alone
    (cd api && sh ../scripts/with-postgres.sh mvn -B test -Dtest=JdbcNoteStorePostgresTest)   # the PostgreSQL repository tests

Every API test runs on SQLite. The repository tests also run on PostgreSQL under `scripts/with-postgres.sh`, which
starts a throwaway server on a free port and exports `JDBC_DATABASE_URL`; without it they are skipped, and `check.sh`
says so.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`.

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
