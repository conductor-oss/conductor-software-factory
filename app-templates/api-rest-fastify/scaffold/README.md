# API

A REST service in TypeScript on Node.js 22: Fastify 5, TypeBox schemas that also make the OpenAPI document,
SQLite by default and PostgreSQL by `DATABASE_URL`, with the same explicit SQL on both, and Conductor for every workflow. It starts with one resource, `notes`,
carried through every layer:

| Layer | Folder | Holds |
|---|---|---|
| Transport | `src/routes/` | routes with TypeBox schemas for params, query, body and every response |
| Domain | `src/domain/` | the rules (`NoteService`) and the interfaces they need (`NoteStore`, `WorkflowStarter`) |
| Persistence | `src/store/` | the database (SQLite or PostgreSQL), the repository (the only SQL), the migration runner |
| Workflows | `src/workers/`, `workflows/` | the Conductor client, the `summarize_note` worker, the `note_published` workflow |

Errors are RFC 9457 problems (`application/problem+json`), all made in `src/errors.ts`. Logs are pino JSON.

## Endpoints

- `POST /api/v1/notes` `{title, body}`: 201 with the note and `workflowId` (the `note_published` run it started)
- `GET /api/v1/notes?limit=20`: `{items: [...]}`, newest first
- `GET /api/v1/notes/{id}`: the note, or a 404 problem
- `GET /healthz` (live), `GET /readyz` (ready while the database answers), `GET /openapi.json` (the OpenAPI document)

## Run it

```sh
./start.sh                      # installs what is missing, starts the API in the background, prints READY api <url>
./stop.sh                       # stops it
./start.sh --help               # every variable it reads
```

No setup: with no `DATABASE_URL` the data is SQLite at `$DATA_DIR/app.db` (`.run/data/app.db`), created and migrated
on the first start (the HTTP process applies `migrations/` before it listens). The API listens on `API_PORT`
(18180); `./start.sh` reads `.env` when there is one (`cp .env.example .env`). Logs are in `.run/api.log`.

PostgreSQL instead: `DATABASE_URL=postgres://app:${POSTGRES_PASSWORD}@127.0.0.1:18432/app ./start.sh`, or everything in Docker:

```sh
docker compose up --build       # the API on API_PORT (18180) and PostgreSQL on DB_PORT (18432), no edits
docker compose down -v
```

Workflows need a Conductor server (`conductor server start`, or any server named by `CONDUCTOR_SERVER_URL`):

```sh
npm run workflows:register      # registers workflows/ on Conductor
npm run worker                  # the Conductor worker process
```

In the image (`docker build -t api .`) the same commands are `node dist/store/migrate.js`,
`node dist/workers/main.js` and the default `node dist/index.js`.

## Test it

```sh
npm test                                    # unit tests: the domain, the HTTP layer (app.inject), the worker
npm run test:db                             # repository tests on a new SQLite file
sh scripts/with-postgres.sh npm run test:db # the same tests on a throwaway PostgreSQL (local, or Docker on 18400-18999)
sh scripts/check.sh                         # what CI runs: install, lint, typecheck, unit tests, both database runs, build
```

## Configure it

Every setting is an environment variable, read once in `src/config.ts` and listed in `.env.example`:

| Variable | What it is |
|---|---|
| `API_PORT`, `HOST` | where the HTTP process listens (18180, 0.0.0.0) |
| `LOG_LEVEL` | pino level (info) |
| `DATABASE_URL` | empty: SQLite at `$DATA_DIR/app.db`; `postgres://...`: that PostgreSQL |
| `DATA_DIR` | where SQLite keeps its file (`.run/data`) |
| `DB_PORT` | docker compose's host port for its PostgreSQL (18432) |
| `CONDUCTOR_SERVER_URL` | the Conductor server's API (`http://localhost:8080/api`, the Conductor CLI's local server) |
| `CONDUCTOR_AUTH_KEY`, `CONDUCTOR_AUTH_SECRET` | an application key for a Conductor server with auth |

## Adding to it

- A resource: a schema'd route file in `src/routes/`, a service in `src/domain/`, a repository in `src/store/`, a
  new numbered migration in `migrations/` (SQL both SQLite and PostgreSQL run), and tests in `test/unit` and `test/db`.
- Anything long-running, retried or scheduled: a workflow in `workflows/`, its task definitions in
  `workflows/tasks/`, its worker in `src/workers/` (added to `workers`), started through `WorkflowStarter`.

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
