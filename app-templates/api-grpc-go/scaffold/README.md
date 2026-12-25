# App

A gRPC service in Go. The API is defined in `proto/`; `make proto` generates `gen/` with pinned plugins (gen/ is
committed, so building needs no protoc). Its data is SQLite by default or PostgreSQL by `DATABASE_URL` (database/sql),
with numbered migrations in `migrations/` applied at start.

The example services are `greeter.v1.GreeterService` and `notes.v1.NotesService` (create, get and list notes, kept in
the database: `internal/service` holds the rules and status codes, `internal/store` the SQL).

## Run locally

    ./start.sh          # builds, starts in the background, prints READY api http://127.0.0.1:18201/readyz
    ./stop.sh           # stops it
    ./start.sh --help   # every variable it reads

    grpcurl -plaintext -d '{"title":"Groceries","body":"milk eggs"}' 127.0.0.1:18200 notes.v1.NotesService/CreateNote
    grpcurl -plaintext 127.0.0.1:18200 notes.v1.NotesService/ListNotes
    grpcurl -plaintext 127.0.0.1:18200 grpc.health.v1.Health/Check

The service listens on two ports, each a variable: **`GRPC_PORT`** (18200) serves gRPC with the standard health
(`grpc.health.v1`) and reflection services, and **`HTTP_PORT`** (18201) serves an HTTP health endpoint in the same
process, for probes that speak HTTP only: `GET /healthz` (200 while the process runs) and `GET /readyz` (200 only while
gRPC reports SERVING and the database answers, else 503). `READY` names the HTTP endpoint.

There is nothing to set up: with no `DATABASE_URL` the data is SQLite at `$DATA_DIR/app.db` (`.run/data/app.db`),
created and migrated on first start. The log is `.run/api.log`. Set the ports in the environment or in `.env`
(`cp .env.example .env`).

**PostgreSQL:** set `DATABASE_URL=postgres://user@host:port/db?sslmode=disable` and run `./start.sh`; the same
migrations apply. `docker compose up --build` runs the service with PostgreSQL 16 on the host ports `GRPC_PORT`,
`HTTP_PORT` and `DB_PORT` (18432; never 5432).

## Test

    sh scripts/check.sh    # make proto (where protoc is installed), gofmt, go vet, go test -race (what CI runs)

The store tests run on SQLite always, and on PostgreSQL too under `scripts/with-postgres.sh` (a throwaway server on a
free port); `check.sh` uses it when PostgreSQL is installed, and says so when not.

## Configure

Every setting is an environment variable, listed in `.env.example`. A migration is a new numbered file in
`migrations/`: `0002_name.sql` when the SQL is the same on both databases, or `0002_name.postgres.sql` with
`0002_name.sqlite.sql` where it differs.

## Build an image

    docker build -t app .   # non-root, distroless; SQLite in /data unless DATABASE_URL is set

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
