"""The pipeline end to end on each store MLflow can keep its runs and registry in: SQLite (the default, a file in
DATA_DIR) and PostgreSQL (DATABASE_URL). The PostgreSQL test runs under scripts/with-postgres.sh, which sets
DATABASE_URL; without it, it is skipped."""

import os
from pathlib import Path

import pytest

from mlpipeline import flow, registry
from mlpipeline.config import PipelineConfig, Settings

RUN_DATE = "2026-01-15"
PG_URL = os.environ.get("DATABASE_URL", "") if os.environ.get("DATABASE_URL", "").startswith("postgres") else ""


def run_twice(settings: Settings, cfg: PipelineConfig) -> None:
    first = flow.run_all(settings, cfg, RUN_DATE, "run-1")
    assert first["decision"] == "register", first["reasons"]
    again = flow.run_all(settings, cfg, RUN_DATE, "run-2")
    assert again["decision"] == "reject", "the same seed trains the same model, which does not beat the champion"
    assert registry.champion(settings, cfg.registry.model_name, cfg.registry.alias) is not None
    assert again["predictions"]["modelVersion"] == "1"


def test_with_no_database_url_the_runs_and_registry_are_kept_in_sqlite_in_data_dir(
    tmp_path: Path, cfg: PipelineConfig
) -> None:
    # mlflow_tracking_uri="": an earlier test's mlflow.set_tracking_uri also set MLFLOW_TRACKING_URI in the environment.
    settings = Settings(data_dir=tmp_path / "data", database_url="", mlflow_tracking_uri="", mlflow_experiment="test")
    assert settings.tracking_uri() == f"sqlite:///{(tmp_path / 'data' / 'mlflow.db').resolve()}"
    run_twice(settings, cfg)
    assert (tmp_path / "data" / "mlflow.db").read_bytes()[:16] == b"SQLite format 3\x00"
    assert any((tmp_path / "data" / "mlartifacts").iterdir()), "the models are kept in DATA_DIR"


@pytest.mark.skipif(not PG_URL, reason="needs a postgres DATABASE_URL: run under scripts/with-postgres.sh")
def test_with_a_postgres_database_url_the_runs_and_registry_are_kept_in_postgres(
    tmp_path: Path, cfg: PipelineConfig
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        database_url=PG_URL,
        mlflow_tracking_uri="",
        mlflow_experiment=f"test-{tmp_path.name}",
    )
    assert settings.tracking_uri().startswith("postgresql://")
    run_twice(settings, cfg)
    assert not (tmp_path / "data" / "mlflow.db").exists()
