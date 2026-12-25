# pipeline

A batch data pipeline: each day's orders file becomes that day's revenue per country and currency, published as a
Parquet partition with a manifest that traces it to its source. Conductor orchestrates it; every stage is a plain
Python function you can run and test without a server.

```
orders_YYYY-MM-DD.csv
  -> extract   (Polars, raw contract)          work/<runId>/extract.parquet
  -> validate  (valid + rejected contracts)    work/<runId>/validate.parquet, rejected.parquet
  -> transform (DuckDB SQL, revenue contract)  work/<runId>/transform.parquet
  -> load      (write-then-rename)             warehouse/daily_revenue/date=YYYY-MM-DD/part-0.parquet
                                               warehouse/rejected_orders/date=YYYY-MM-DD/part-0.parquet
                                               warehouse/_manifests/date=YYYY-MM-DD/<runId>.json
```

## Layout

- `src/pipeline/stages/`: the stages, `extract`, `validate`, `transform`, `load`. Each one's result depends only on
  its arguments.
- `src/pipeline/contracts.py`: the Pandera schemas, one per stage boundary. A column changes here first.
- `src/pipeline/flow.py`: the steps (a stage over files) and `run_all`, the workflow's order.
- `src/pipeline/storage.py`, `manifest.py`: partitions, write-then-rename, hashes, the run manifest.
- `src/pipeline/workers.py`, `main.py`: the Conductor workers. `conductor.py` starts runs. `run.py` is the local runner.
- `workflows/daily_orders.json`, `workflows/tasks/*.json`: the workflow, and one task definition per stage. Retries
  are set in the task definitions, and no timeout is set anywhere.
- `tests/fixtures/`: a small committed dataset (16 orders, 5 of them broken on purpose) and the golden output.

## Start and stop

```sh
./start.sh          # installs from the pins the first time, runs the pipeline once on the bundled sample,
                    # prints `DONE pipeline <partition>`, then starts the status page: `READY status <url>`
./stop.sh           # stops the status page, the workers and a run in progress
./start.sh --help   # every variable it reads
```

`start.sh` runs `python -m pipeline.run --date $PIPELINE_SAMPLE_DATE` on `sample/orders_2026-01-15.csv` (30 orders,
one broken on purpose so `rejected_orders` has a row) and writes under `DATA_DIR` (default `.run/data`, gitignored):
the run's log is `.run/run.log` and its result `.run/run.json`. The status page (`STATUS_PORT`, default 18140)
answers `GET /` with the latest manifest of every published date and `GET /healthz` with 200.

The pipeline keeps no database: its data is the Parquet warehouse under `DATA_DIR`, read with DuckDB.

With `CONDUCTOR_SERVER_URL` set, `start.sh` also registers the workflow (`scripts/register.sh`) and starts the
workers (`.run/workers.log`); unset, it says so and runs locally only.

Another date or source:

```sh
PIPELINE_SOURCE_DIR=tests/fixtures/orders PIPELINE_MAX_REJECT_RATIO=0.5 \
  uv run python -m pipeline.run --date 2026-01-15
```

## Run it on Conductor

```sh
export CONDUCTOR_SERVER_URL=http://localhost:8080/api
sh scripts/register.sh                                  # task definitions and the workflow, version 1
uv run python -m pipeline.main                          # the workers (or the Docker image, below)
uv run python -m pipeline.conductor --date 2026-01-15   # one run
uv run python -m pipeline.conductor --date 2026-01-01 --until 2026-01-07   # a backfill, one run per date
```

For a daily run, schedule the `daily_orders` workflow on the Conductor server's scheduler. Do not add a cron
library or an in-process loop. A failed task is retried as its definition says. A broken contract fails the task as
a terminal error, because a retry would fail the same way. Rerunning a date replaces that date's partitions.

## Test

```sh
sh scripts/check.sh   # what CI runs: install from the pins, ruff, ruff format, mypy, the workflow rules, pytest
```

The tests run on `tests/fixtures`. They check that each contract accepts good data and refuses bad data, that the
transform's output matches `tests/fixtures/golden/`, that a rerun replaces its partition, that the manifest is
written, and that DuckDB can read what was published.

## Configure

Every setting comes from the environment (or `.env`, which `start.sh` reads) and is listed in `.env.example`:
`STATUS_PORT`, `STATUS_HOST`, `PIPELINE_SOURCE_DIR`, `PIPELINE_SAMPLE_DATE`, `DATA_DIR`, `PIPELINE_MAX_REJECT_RATIO`
and `CONDUCTOR_SERVER_URL`. All workers of one run must see the same `DATA_DIR`, so use a shared volume when they run
on more than one host.

## Container

```sh
docker build -t pipeline .
docker run --rm -e CONDUCTOR_SERVER_URL=http://host.docker.internal:8080/api pipeline   # the workers
docker run --rm pipeline python -m pipeline.run --date 2026-01-15                       # one run on the sample
docker run --rm -p 18140:18140 pipeline python -m pipeline.status                       # the status page
```

The image runs as a user with no privileges and writes under `/data` (mount a volume there).

Commit `uv.lock` after the first `uv sync`. From then on, `scripts/check.sh` installs with `--locked`.
