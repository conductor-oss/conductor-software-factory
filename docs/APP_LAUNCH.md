# Starting, stopping and packaging an app

Runnable app templates provide these defaults when a project is created. A project may change its launch process or
remove its scripts and container files. Build acceptance checks cover the requested behavior.

## Readiness

Build scenarios, QA and shared QA keep probing the configured URL after a launcher exits successfully.
A signal, a nonzero exit or a spawn failure fails startup. An HTTP response below 500 lets the scenario
begin. Keep application assertions in the scenario. Use the project stop script for services in separate
process groups. See the [runtime safety model](RUNTIME_SAFETY.md).

## The contract

- **`./start.sh`** at the repository root, executable (`#!/usr/bin/env bash`, mode 755). It:
  - installs what is missing (dependencies, a build) the first time;
  - starts every part in the background, its log in `.run/<part>.log` and its process id in `.run/<part>.pid`;
  - waits until each part answers, then prints one line per part, `READY <part> <url>` (`READY web http://127.0.0.1:18120`),
    and exits 0. A pipeline runs once on its sample data and prints `DONE <part> <output path>`;
  - fails with the reason and the end of the part's log when a part does not start;
  - says what is already running when run twice, and `./start.sh --help` lists every variable it reads.
- **`./stop.sh`** stops what `start.sh` started (each part's process group), waits until it has exited, removes the
  process-id files and exits 0, also when nothing runs.
- **Data: SQLite by default, no setup.** With no `DATABASE_URL`, the app keeps its data in a SQLite file under
  `$DATA_DIR` (default `.run/data`), created and migrated on first start. `DATABASE_URL` (Postgres and the like)
  overrides it; the docker compose file sets it. Tests run against SQLite too, and against Postgres where the
  template has a Postgres test.
- **Ports.** Each port is a variable, `<PART>_PORT`, listed in `.env.example` and read by `start.sh`
  (`${API_PORT:-18100}`), which also reads `.env` when there is one. The templates take their defaults between 18000
  and 19999, where nothing common listens; an existing app may keep its own default. No default is a port a
  developer's machine already uses: 3000, 3001, 4200, 5000, 5001, 5173, 5432, 6379, 7001, 8000, 8080, 8085, 8888,
  9000, 9090 and the rest of `BUSY_PORTS` (Grafana, Postgres, Tomcat, Prometheus, Redis, Kafka, dev servers).
  Inside a container a part may listen on its usual port; what compose maps on the host is a variable from the band
  (`"127.0.0.1:${DB_PORT:-18432}:5432"`). Only the local host needs access to a scaffold database.
- **Docker.** A multi-stage, non-root `Dockerfile` per part that runs (one at the root for an app of one part).
  With more than one part, a `docker-compose.yml` runs every part with its database: `docker compose up` works with
  no edits.
- **Libraries** have none of this; a command-line tool (`appType` cli) has a Dockerfile and nothing to start. A mobile app's `start.sh` serves its web build; its Dockerfile builds and serves
  the same.

## Verifying a template

Generate a fresh project from the template. From that project's root, run the factory's
`workers/defaults/checks/app_starts.py` with Python. It chooses ports and an empty data directory, starts the app,
checks each endpoint and its SQLite data where applicable, and stops it. For a themed web app it also checks the
rendered page with `app_theme.mjs`. The factory's `common.app_launch.check` checks the files and settings on disk.
