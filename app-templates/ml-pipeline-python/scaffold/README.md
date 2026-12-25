# mlpipeline

An ML pipeline that trains a churn classifier on labelled customers and judges it on a held-out set against explicit
thresholds. It registers the model in MLflow only when it meets every threshold and beats the current champion.
Then it scores the rows to score with the champion. Conductor orchestrates it, and every stage is a plain Python
function.

```
customers.csv
  -> ml_prepare   (Polars: checked, deduplicated, split by a stable hash of the id)
  -> ml_features  (the same columns at training and at prediction)
  -> ml_train     (scikit-learn under the config's seed; an MLflow run with params, seed, hashes and the model)
  -> ml_evaluate  (held-out metrics, the champion's, the gate's decision: register | reject)
  -> SWITCH gate  register -> ml_register (new version, `champion` alias, model card)
  -> ml_predict   (the champion scores customers_to_score.csv -> predictions/date=YYYY-MM-DD/part-0.parquet)
```

## Layout

- `configs/pipeline.yaml`: the data, features, model and seed, gate thresholds and registry name. It is read into
  the typed models in `src/mlpipeline/config.py`, and an unknown key is refused.
- `src/mlpipeline/stages/`: `prepare`, `features`, `train`, `evaluate`, `gate` (pure: the registration rule) and
  `predict`.
- `src/mlpipeline/registry.py`: all of the MLflow code: runs, the registry and the champion alias.
  `model_card.py` holds the card.
- `src/mlpipeline/flow.py`: the steps (a stage over files and MLflow) and `run_all`, the workflow's order.
- `src/mlpipeline/workers.py`, `main.py`: the Conductor workers. `conductor.py` starts runs. `run.py` is the local
  runner.
- `workflows/ml_pipeline.json`, `workflows/tasks/*.json`: the workflow and one task definition per stage. Retries
  are set in the definitions, and no timeout is set anywhere. The gate is a `SWITCH`.
- `tests/fixtures/`: 240 labelled customers and 12 customers to score.

## Start and stop

```sh
./start.sh          # installs from the pins the first time, runs the whole pipeline once on the bundled fixture,
                    # prints `DONE pipeline <predictions partition>`, then starts the status page: `READY status <url>`
./stop.sh           # stops the status page, the workers and a run in progress
./start.sh --help   # every variable it reads
```

`start.sh` runs `python -m mlpipeline.run --date $ML_SAMPLE_DATE` with `configs/pipeline.yaml` (the 240 labelled
customers and 12 to score in `tests/fixtures`). Everything it writes is under `DATA_DIR` (default `.run/data`,
gitignored): MLflow's runs and registry in SQLite (`mlflow.db`, created and migrated by MLflow on the first run, no
setup), the models (`mlartifacts/`), the model cards (`model_cards/`) and the predictions
(`predictions/date=YYYY-MM-DD/`). The run's log is `.run/run.log` and its result `.run/run.json`. The status page
(`STATUS_PORT`, default 18150) answers `GET /` with the champion, its metrics, the model cards and the published
prediction dates, and `GET /healthz` with 200.

The first run registers version 1 as the champion. A rerun with the same config trains the same model under the
same seed, which does not beat the champion, so the gate refuses it and the champion scores again. A model is
registered only when a change (features, estimator, parameters) improves the primary metric.

With `CONDUCTOR_SERVER_URL` set, `start.sh` also registers the workflow (`scripts/register.sh`) and starts the
workers (`.run/workers.log`); unset, it says so and runs locally only.

### PostgreSQL

Set `DATABASE_URL=postgres://user:password@host:port/db` and MLflow keeps its runs and registry there (through
psycopg2; MLflow creates its tables on first use). `scripts/with-postgres.sh <command>` runs a command against a
throwaway PostgreSQL in Docker (`postgres:16.11`) on a free host port, never 5432. `MLFLOW_TRACKING_URI` names an
MLflow server instead and wins over both.

### The runs in MLflow's UI

```sh
uv run mlflow ui --backend-store-uri sqlite:///.run/data/mlflow.db --port 18151
```

## Run it on Conductor

```sh
export CONDUCTOR_SERVER_URL=http://localhost:8080/api
sh scripts/register.sh                                   # task definitions and the workflow, version 1
uv run python -m mlpipeline.main                         # the workers (or the Docker image)
uv run python -m mlpipeline.conductor --date 2026-01-15  # one run
```

For a regular retrain or scoring run, schedule the `ml_pipeline` workflow on the Conductor server. Do not add a
cron library or an in-process loop. Every worker must use the same store (`DATABASE_URL` or `MLFLOW_TRACKING_URI`) and the same `DATA_DIR`: in a
deployment, PostgreSQL or an MLflow server, and a shared volume.

## Test

```sh
sh scripts/check.sh   # what CI runs: install from the pins, ruff, ruff format, mypy, the workflow rules, pytest,
                      # then the store test against a throwaway PostgreSQL (scripts/with-postgres.sh, Docker)
```

The tests run on `tests/fixtures` against a throwaway MLflow store. They check that training is deterministic under
the fixed seed, that the gate refuses a model below a threshold or one no better than the champion, that the
whole pipeline runs end to end (register, model card, predictions), and that it does so with MLflow on SQLite and
on PostgreSQL.

## Configure

- The pipeline: `configs/pipeline.yaml`. Its hash is logged with every run.
- The deployment: environment variables (or `.env`, which `start.sh` reads), all listed in `.env.example`:
  `STATUS_PORT`, `STATUS_HOST`, `DATA_DIR`, `DATABASE_URL` (default: SQLite in `DATA_DIR`), `MLFLOW_TRACKING_URI`,
  `MLFLOW_EXPERIMENT`, `ML_CONFIG`, `ML_SAMPLE_DATE`, `ML_MODEL_CARD_DIR` (default `DATA_DIR/model_cards`) and
  `CONDUCTOR_SERVER_URL`.
- PyTorch is an optional extra. An app that needs it runs `uv sync --extra torch` and adds its estimator next to
  scikit-learn's in `stages/train.py`.

## Container

```sh
docker build -t mlpipeline .
docker run --rm -e CONDUCTOR_SERVER_URL=http://host.docker.internal:8080/api mlpipeline   # the workers
docker run --rm mlpipeline python -m mlpipeline.run --date 2026-01-15                     # one run on the fixture
docker run --rm -p 18150:18150 mlpipeline python -m mlpipeline.status                     # the status page
```

The image runs as a user with no privileges and writes under `/data` (mount a volume there); give it `DATABASE_URL`
for PostgreSQL.

Commit `uv.lock` after the first `uv sync`. From then on, `scripts/check.sh` installs with `--locked`.
