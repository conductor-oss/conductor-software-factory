from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from mlpipeline.config import PipelineConfig, load_config
from tests.conftest import ROOT


def test_the_shipped_config_loads_with_its_seed_and_thresholds() -> None:
    cfg = load_config(ROOT / "configs" / "pipeline.yaml")
    assert cfg.model.seed == 42
    assert cfg.gate.thresholds == {"roc_auc": 0.80, "f1": 0.60}


def test_a_config_key_the_models_do_not_know_is_refused(tmp_path: Path) -> None:
    doc = yaml.safe_load((ROOT / "configs" / "pipeline.yaml").read_text())
    doc["model"]["sed"] = 7
    with pytest.raises(ValidationError, match="sed"):
        PipelineConfig.model_validate(doc)


def test_a_threshold_on_a_metric_the_evaluation_does_not_measure_is_refused() -> None:
    doc = yaml.safe_load((ROOT / "configs" / "pipeline.yaml").read_text())
    doc["gate"]["thresholds"]["auc"] = 0.9
    with pytest.raises(ValidationError, match="unknown metrics"):
        PipelineConfig.model_validate(doc)


def test_the_config_hash_changes_with_the_config(cfg: PipelineConfig) -> None:
    other = cfg.model_copy(update={"model": cfg.model.model_copy(update={"seed": 7})})
    assert cfg.digest() != other.digest() and cfg.digest() == cfg.model_copy().digest()
