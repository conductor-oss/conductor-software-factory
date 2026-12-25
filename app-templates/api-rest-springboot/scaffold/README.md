# App

A REST service: Java 21, Spring Boot 4.1 (Spring MVC), SQLite by default and PostgreSQL by `DATABASE_URL`, through
JdbcClient with Flyway migrations, Conductor for workflows. The API is described in `api/openapi.yaml`; errors are
RFC 9457 problems.

The example resource is `notes`: `POST /api/v1/notes` stores a note and starts the `notes_indexing` workflow, whose
`notes_count_words` worker (in this service) counts the note's words and stores the count.

| Layer | Package | Holds |
|---|---|---|
| Transport | `com.example.app.api` | controllers and the problem-details advice |
| Domain | `com.example.app.domain` | the rules (`NoteService`) and the ports it needs (`NoteStore`, `Workflows`) |
| Persistence | `com.example.app.persistence` | the database choice (`Database`), SQL over JdbcClient; the schema is `src/main/resources/db/migration/{sqlite,postgresql}` |
| Workflows | `com.example.app.workflow`, `workflows/` | the Conductor client, the workers, the definitions |

## Run locally

    ./start.sh                          # builds the jar the first time, starts the service, prints READY api <url>
    curl -si localhost:18180/api/v1/notes -H 'Content-Type: application/json' -d '{"title":"Groceries","body":"milk eggs"}'
    curl -s localhost:18180/api/v1/notes/1
    ./stop.sh                           # stops it (graceful: requests and tasks in flight finish)

No setup: with no `DATABASE_URL` the data is in SQLite, `$DATA_DIR/app.db` (default `.run/data`), created and
migrated on first start. The log is `.run/api.log`. `./start.sh --help` lists every variable it reads.

| Variable | Default | What |
|---|---|---|
| `API_PORT` | 18180 | the HTTP port |
| `DATA_DIR` | `.run/data` | where the SQLite database lives |
| `DATABASE_URL` | empty (SQLite) | `postgres://user@host:port/db` to use PostgreSQL |
| `DB_PORT` | 18432 | PostgreSQL's host port under docker compose |
| `CONDUCTOR_SERVER_URL` | empty | the Conductor API, e.g. `http://localhost:8080/api` for `conductor server start` |

Set them in the environment or in `.env` (copy `.env.example`).

### Workflows

Without `CONDUCTOR_SERVER_URL` the service runs and stores notes, but starts no workflow (the log says so) and its
workers do not poll, so `wordCount` stays null. With a Conductor server:

    conductor server start              # a local Conductor server
    export CONDUCTOR_SERVER_URL=http://localhost:8080/api
    sh scripts/register.sh              # registers workflows/ on CONDUCTOR_SERVER_URL
    ./start.sh

### PostgreSQL

    DATABASE_URL=postgres://app:${POSTGRES_PASSWORD}@127.0.0.1:18432/app ./start.sh     # any PostgreSQL 16
    docker compose up --build           # the service and PostgreSQL 16, on API_PORT and DB_PORT

Flyway applies `db/migration/postgresql` there and `db/migration/sqlite` on SQLite: the same versions, each in its
dialect. A schema change is a new `V<n>__name.sql` in both folders.

`/actuator/health/liveness` answers while the process runs; `/actuator/health/readiness` is UP only while the database
answers.

## Test

    sh scripts/check.sh                 # compile, every test, the package (what CI runs)
    sh scripts/with-postgres.sh mvn -B test -Dtest=JdbcNoteStorePostgresTest   # the PostgreSQL repository tests alone

Every test runs on SQLite. The repository tests also run on PostgreSQL under `scripts/with-postgres.sh`, which starts
a throwaway server on a free port and exports `JDBC_DATABASE_URL`; without it they are skipped, and `check.sh` says so.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`.

## Build an image

    docker build -t app .

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
