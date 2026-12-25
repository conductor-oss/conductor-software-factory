# App

A web app: a React 19 front end (Vite, TypeScript) in `web/`, wearing the UX theme in `web/src/styles`, and a Go API
in `api/` on the standard library (`net/http` routing, OpenAPI first, RFC 9457 problems, log/slog), SQLite by default
or PostgreSQL by `DATABASE_URL`, and Conductor for every workflow.

The example resource is `notes`, through every layer: the screen (`web/src/App.tsx`) lists notes and adds one through
`web/src/api.ts`; `POST /api/v1/notes` (`api/openapi.yaml`) stores it and starts the `notes_indexing` workflow, whose
`notes_count_words` worker (in the API) counts its words; the screen shows the count once it is set.

| Layer | Folder | Holds |
|---|---|---|
| Screens | `web/src/App.tsx`, `web/src/styles` | React components built from the theme's `ui-*` classes and components |
| API client | `web/src/api.ts` | the only place the front end calls the API |
| Contract | `api/openapi.yaml` | every route, request, response and problem |
| Transport | `api/internal/http` | routes, decoding, responses, problem details |
| Domain | `api/internal/domain` | the rules: validation, paging, indexing |
| Persistence | `api/internal/store` | SQL over database/sql (SQLite or PostgreSQL) and the numbered migrations it applies at start |
| Workflows | `api/internal/conductor`, `workflows/` | the Conductor client, the workers, the definitions |

## Run locally

    ./start.sh          # installs what is missing, starts both parts in the background:
                        #   READY api http://127.0.0.1:18100/api/v1/notes
                        #   READY web http://127.0.0.1:18120/
    ./stop.sh           # stops them
    ./start.sh --help   # every variable it reads

Open the web URL. There is nothing to set up: with no `DATABASE_URL` the API keeps its data in SQLite at
`$DATA_DIR/app.db` (`.run/data/app.db`), created and migrated on first start. The logs are `.run/api.log` and
`.run/web.log`. The ports are `API_PORT` (18100) and `WEB_PORT` (18120); set them in the environment or in `.env`
(`cp .env.example .env`). The web server forwards `/api` to the API, so the page calls it on its own origin.

**PostgreSQL:** set `DATABASE_URL=postgres://user@host:port/db?sslmode=disable` and run `./start.sh`; the same
migrations apply. `docker compose up --build` runs the whole app (web on nginx, the API, PostgreSQL 16) on the host
ports `WEB_PORT`, `API_PORT` and `DB_PORT` (18432; never 5432).

**Workflows:** start a Conductor server (`conductor server start`, or any server), then

    export CONDUCTOR_SERVER_URL=http://localhost:8080/api
    sh scripts/register.sh      # registers workflows/ on CONDUCTOR_SERVER_URL
    ./stop.sh && ./start.sh

`/healthz` answers while the API runs; `/readyz` answers 200 only while the database answers.

## Test

    sh scripts/check.sh         # the API: gofmt, go vet, golangci-lint, build, tests; the web: types, tests, build

The store tests run on SQLite always, and on PostgreSQL too under `scripts/with-postgres.sh` (a throwaway server on a
free port); `check.sh` uses it when PostgreSQL is installed, and says so when not.

## Configure

Every setting is an environment variable, listed with an example in `.env.example`. A migration is a new numbered
file in `api/internal/store/migrations`: `0002_name.sql` when the SQL is the same on both databases, or
`0002_name.postgres.sql` with `0002_name.sqlite.sql` where it differs.

## Build the images

    docker build -t app-api api    # the API: distroless, non-root; SQLite in /data unless DATABASE_URL is set
    docker build -t app-web web    # the front end: the static build on nginx-unprivileged, non-root

### Local database password

Compose uses a public development default and publishes PostgreSQL on loopback.
For a new database, export a URL-safe password before starting Compose, for example
`export POSTGRES_PASSWORD="$(openssl rand -hex 24)"`. Keep it in your local environment.
Existing volumes retain the password used at initialization. Supply separate credentials for deployment.
