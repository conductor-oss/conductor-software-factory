# App

A REST API in Python 3.12: a Flask 3 app factory with blueprints, Pydantic v2 for every request and response,
explicit SQL on SQLite (the default, no setup) or PostgreSQL (`DATABASE_URL`), numbered SQL migrations, RFC 9457
problem details for every error, gunicorn to serve it, and Conductor for any work longer than a request.

## Run locally

    ./start.sh        # installs the pins into .venv the first time, starts the API, prints `READY api <url>`
    ./stop.sh         # stops it
    ./start.sh --help # every variable it reads

The API answers on `http://127.0.0.1:18110` (`API_PORT`). Its data is a SQLite file, `.run/data/app.db`
(`DATA_DIR`), created and migrated on first start. Logs are in `.run/api.log`.

    curl -s localhost:18110/api/v1/notes -H 'content-type: application/json' -d '{"title":"Plan","body":"one two"}'
    curl -s localhost:18110/api/v1/notes

### PostgreSQL

Set `DATABASE_URL=postgres://user@host:port/db` (in `.env` or the environment) and start again: the same
migrations run on PostgreSQL. For a disposable database, run `export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`, then `docker run -d --name app-pg -e POSTGRES_USER=app
-e POSTGRES_PASSWORD -e POSTGRES_DB=app -p 127.0.0.1:18432:5432 postgres:16.11`, then
`DATABASE_URL=postgres://app:${POSTGRES_PASSWORD}@127.0.0.1:18432/app ./start.sh`.

### Workflows (Conductor)

With `CONDUCTOR_SERVER_URL` empty the API runs and `POST /api/v1/notes/{id}/digest` answers a 503 problem. Name a
Conductor server (`conductor server start` runs one locally) and `./start.sh` registers `workflows/*.json` and starts
the worker (`app-worker`, log in `.run/worker.log`), which runs the workflows' tasks.

## Layout

- `src/app/factory.py`: `create_app()`, the app factory; `src/app/wsgi.py` the entry gunicorn serves
- `src/app/api/`: blueprints and request/response models (HTTP only)
- `src/app/domain/`: the rules (no HTTP, no SQL)
- `src/app/persistence/`: repositories, the only place with SQL
- `src/app/db.py`: SQLite or PostgreSQL behind one small interface (`%s` placeholders, bound parameters)
- `src/app/migrations/`: `001_init.sql`, `002_...`: the only way the schema changes, applied when gunicorn starts
  and by `app-migrate`
- `src/app/workflow/`: the Conductor client, the worker (`app-worker`) and `app-register-workflows`
- `workflows/`: Conductor workflow and task definitions
- `gunicorn.conf.py`: gunicorn's settings

## Test

    sh scripts/check.sh

lints (ruff), type-checks (mypy, strict), runs every test on SQLite, runs the repository tests again against a
throwaway PostgreSQL started by `scripts/with-postgres.sh` (Docker, or a local `initdb`, on a free port, never 5432)
and builds the wheel.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`: `API_PORT`, `HOST`,
`DATABASE_URL`, `DATA_DIR`, `CONDUCTOR_SERVER_URL` (and `CONDUCTOR_AUTH_KEY` / `CONDUCTOR_AUTH_SECRET` for a server
that needs them), `WEB_CONCURRENCY`, `LOG_LEVEL`.

## Container

    docker build -t app .
    docker run -p 18110:18110 app                                   # SQLite in the container's /data
    docker run -p 18110:18110 -e DATABASE_URL=postgres://... app    # PostgreSQL
