import json
from pathlib import Path

import polars as pl
import pytest

from mlpipeline import flow, registry, run, storage
from mlpipeline.config import PipelineConfig, Settings
from tests.conftest import ROOT, with_model

RUN_DATE = "2026-01-15"


def test_the_first_model_that_meets_the_thresholds_becomes_the_champion_with_a_model_card(
    settings: Settings, cfg: PipelineConfig
) -> None:
    result = flow.run_all(settings, cfg, RUN_DATE, "run-1")
    assert result["decision"] == "register", result["reasons"]
    assert result["version"] == "1"
    champion = registry.champion(settings, cfg.registry.model_name, cfg.registry.alias)
    assert champion is not None and champion[0] == "1"
    assert champion[1]["roc_auc"] == pytest.approx(result["metrics"]["roc_auc"])
    card = Path(result["modelCard"]).read_text()
    assert "Seed: 42" in card and "roc_auc" in card and "Intended use" in card
    predictions = pl.read_parquet(Path(result["predictions"]["partition"]) / storage.PART)
    assert predictions.height == 12
    assert predictions["model_version"].unique().to_list() == ["1"]
    assert predictions["churn_probability"].is_between(0.0, 1.0).all()


def test_the_gate_refuses_a_worse_model_and_the_champion_keeps_scoring(settings: Settings, cfg: PipelineConfig) -> None:
    flow.run_all(settings, cfg, RUN_DATE, "run-1")
    worse = with_model(cfg, n_estimators=1, max_depth=1, min_samples_leaf=50)
    result = flow.run_all(settings, worse, RUN_DATE, "run-2")
    assert result["decision"] == "reject"
    assert result["version"] == ""
    assert any("champion" in r or "below the threshold" in r for r in result["reasons"]), result["reasons"]
    champion = registry.champion(settings, cfg.registry.model_name, cfg.registry.alias)
    assert champion is not None and champion[0] == "1"
    assert result["predictions"]["modelVersion"] == "1"


def test_retraining_the_same_config_does_not_replace_the_champion(settings: Settings, cfg: PipelineConfig) -> None:
    first = flow.run_all(settings, cfg, RUN_DATE, "run-1")
    again = flow.run_all(settings, cfg, RUN_DATE, "run-2")
    assert again["metrics"] == first["metrics"], "the same seed and data train the same model"
    assert again["decision"] == "reject"
    assert again["reasons"] == [
        f"roc_auc {first['metrics']['roc_auc']:.4f} does not beat the champion's {first['metrics']['roc_auc']:.4f}"
    ]


def test_with_no_champion_prediction_is_skipped_and_the_run_completes(settings: Settings, cfg: PipelineConfig) -> None:
    impossible = cfg.model_copy(update={"gate": cfg.gate.model_copy(update={"thresholds": {"roc_auc": 1.01}})})
    result = flow.run_all(settings, impossible, RUN_DATE, "run-1")
    assert result["decision"] == "reject"
    assert result["predictions"] == {"skipped": "no champion model of churn-classifier yet", "rows": 0}


def test_the_local_runner_runs_the_pipeline(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", settings.mlflow_tracking_uri)
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("ML_MODEL_CARD_DIR", str(settings.card_dir()))
    assert run.main(["--date", RUN_DATE, "--run-id", "local-1"]) == 0
    assert json.loads(capsys.readouterr().out)["decision"] == "register"
