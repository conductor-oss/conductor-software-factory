# App

A REST service in Go: the standard library's `net/http` router, SQLite by default or PostgreSQL by `DATABASE_URL`
(database/sql), Conductor for workflows. The API is described in `api/openapi.yaml`; errors are RFC 9457 problems.

The example resource is `notes`: `POST /api/v1/notes` stores a note and starts the `notes_indexing` workflow, whose
`notes_count_words` worker (in this service) counts the note's words and stores the count.

| Layer | Folder | Holds |
|---|---|---|
| Transport | `internal/http` | routes, decoding, responses, problem details |
| Domain | `internal/domain` | the rules: validation, paging, indexing |
| Persistence | `internal/store` | SQL over database/sql (SQLite or PostgreSQL), and the numbered migrations it applies at start |
| Workflows | `internal/conductor`, `workflows/` | the Conductor client, the workers, the definitions |
| Entry | `cmd/server` | configuration, wiring, graceful shutdown |

## Run locally

    ./start.sh                          # builds, starts in the background, prints READY api http://127.0.0.1:18100/api/v1/notes
    ./stop.sh                           # stops it
    ./start.sh --help                   # every variable it reads

    curl -si localhost:18100/api/v1/notes -d '{"title":"Groceries","body":"milk eggs"}'
    curl -s localhost:18100/api/v1/notes/1         # wordCount is set once the workflow has run

There is nothing to set up: with no `DATABASE_URL` the data is SQLite at `$DATA_DIR/app.db` (`.run/data/app.db`),
created and migrated on first start. The log is `.run/api.log`. The port is `API_PORT` (default 18100); set it in the
environment or in `.env` (`cp .env.example .env`).

**PostgreSQL:** set `DATABASE_URL=postgres://user@host:port/db?sslmode=disable` and run `./start.sh`; the same
migrations apply. `docker compose up --build` runs the service with PostgreSQL 16 (host ports `API_PORT`, 18100, and
`DB_PORT`, 18432; never 5432).

**Workflows:** start a Conductor server (`conductor server start`, or any server), then

    export CONDUCTOR_SERVER_URL=http://localhost:8080/api
    sh scripts/register.sh              # registers workflows/ on CONDUCTOR_SERVER_URL
    ./stop.sh && ./start.sh

`/healthz` answers while the process is up; `/readyz` answers 200 only while the database answers. On SIGTERM the
service stops accepting requests and polling for tasks, and exits once the requests and tasks in flight are done.

## Test

    sh scripts/check.sh                 # gofmt, go vet, golangci-lint, build, every test (what CI runs)
    sh scripts/with-postgres.sh go test ./internal/store/...   # the store tests on SQLite and PostgreSQL

The store tests run on SQLite always, and on PostgreSQL too under `scripts/with-postgres.sh`, which starts a throwaway
server on a free port and exports `DATABASE_URL`; `check.sh` uses it when PostgreSQL is installed, and says so when not.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`. A migration is a new numbered
file in `internal/store/migrations`: `0002_name.sql` when the SQL is the same on both databases, or
`0002_name.postgres.sql` with `0002_name.sqlite.sql` where it differs.

## Build an image

    docker build -t app .               # non-root, distroless; SQLite in /data unless DATABASE_URL is set

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
