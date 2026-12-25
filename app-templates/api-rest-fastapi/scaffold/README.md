# App

A REST API in Python 3.12: FastAPI with Pydantic v2, explicit SQL on SQLite (the default) or PostgreSQL, numbered SQL
migrations, RFC 9457 problem details for every error, and Conductor for any work longer than a request.

## Run locally

    ./start.sh        # installs the first time, starts the API in the background, prints `READY api <url>`
    ./stop.sh         # stops it

No setup: with no `DATABASE_URL` the data is SQLite in `$DATA_DIR/app.db` (default `.run/data`), created and migrated
on first start. The log is `.run/api.log`. `./start.sh --help` lists every variable it reads.

    curl -s localhost:18100/api/v1/notes -H 'content-type: application/json' -d '{"title":"Plan","body":"one two"}'
    curl -s localhost:18100/api/v1/notes

### Ports

The API listens on `API_PORT` (default 18100). Set it in the environment or in `.env` (`cp .env.example .env`):
`API_PORT=18200 ./start.sh`.

### PostgreSQL

Set `DATABASE_URL=postgres://user:password@host:port/db` and start again: the same migrations run on PostgreSQL.
A throwaway one for a command: `sh scripts/with-postgres.sh .venv/bin/app` (Docker, or a local `initdb`, on a free port).

### Workflows (Conductor)

The digest (`POST /api/v1/notes/{id}/digest`) runs as the Conductor workflow `note_digest`. With
`CONDUCTOR_SERVER_URL` set (a local server: `conductor server start`), `./start.sh` registers `workflows/` and starts
the worker (`.run/worker.log`); without it the API runs and a digest answers 503.

## Layout

- `src/app/api/`: routes and request/response models (HTTP only)
- `src/app/domain/`: the rules (no HTTP, no SQL)
- `src/app/persistence/`: repositories, the only place with SQL
- `src/app/db.py`: SQLite or PostgreSQL behind one small interface (`%s` placeholders, bound parameters)
- `src/app/migrations/`: `001_init.sql`, `002_...`: the only way the schema changes, applied when the API starts
  (or by `app-migrate`)
- `src/app/workflow/`: the Conductor client, the worker (`app-worker`) and `app-register-workflows`
- `workflows/`: Conductor workflow and task definitions

## Test

    sh scripts/check.sh

lints (ruff), type-checks (mypy, strict), runs every test on SQLite, runs the repository tests again on a throwaway
PostgreSQL (`scripts/with-postgres.sh`: Docker, or `initdb`/`pg_ctl` on the PATH) and builds the wheel.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`: `API_PORT`, `HOST`,
`DATABASE_URL`, `DATA_DIR`, `CONDUCTOR_SERVER_URL` (and `CONDUCTOR_AUTH_KEY` / `CONDUCTOR_AUTH_SECRET` for a server
that needs them), `LOG_LEVEL`.

## Container

    docker build -t app .
    docker run -p 18100:18100 -v app-data:/data app                                # SQLite in the volume
    docker run -p 18100:18100 -e DATABASE_URL=postgres://user:pw@host:5432/db app  # PostgreSQL
