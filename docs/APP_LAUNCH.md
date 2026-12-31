# Starting, stopping and packaging an app

Runnable app templates provide these defaults when a project is created. A project may change its launch process or
remove its scripts and container files. Build acceptance checks cover the requested behavior.

## Readiness

Build scenarios, QA and shared QA probe the configured URL while the process runs and after a
background launcher returns. A clean exit alone cannot make a service ready. Spawn failures,
signals and crashes abort startup. The application URL checks reachability (HTTP below 500).
A dedicated [QA dependency health URL](QA.md) requires a 2xx response. Each check runs against
the assigned port. Generated scripts recheck ownership and the saved URL before reporting a
part as already running. The scaffold smoke check verifies the announced URLs and output files.
Use the project stop script for services in separate process groups. See the
[runtime safety model](RUNTIME_SAFETY.md).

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
- **Ports.** Give each host endpoint a named variable such as `API_PORT` or `WEB_PORT`.
  Generated launchers pick dynamic ports, remember them under `RUN_DIR` and print the actual URLs.
  Manual environment overrides and container-internal ports keep their intended values. Tests should
  use the returned URL. Passing a literal like `8080` as a port variable is invalid.
  A QA recipe can use `"ports": ["WEB_PORT", "API_PORT"]` and
  `"url": "http://127.0.0.1:{WEB_PORT}/"`. Declare shared dependency ports in `services.ports`.
  Keep an identity provider with its own application if it registers a fixed callback.
  Use `scripts/csf-port WEB_PORT API_PORT` to obtain a JSON mapping, or `scripts/csf-port` for a single number.
  The helper checks availability at allocation. An external process can still win the bind race.
  Use the managed launch path for automatic collision recovery and verified readiness.
  The launch checks require Python 3, curl, ps and lsof on PATH.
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
