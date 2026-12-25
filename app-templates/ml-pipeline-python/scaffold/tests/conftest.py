from pathlib import Path

import pytest

from mlpipeline.config import PipelineConfig, Settings, load_config

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def with_model(cfg: PipelineConfig, **params: int | float | str | None) -> PipelineConfig:
    """``cfg`` with other estimator parameters (or another seed, given as ``seed=``)."""
    seed = params.pop("seed", None)
    model = cfg.model.model_copy(
        update={"params": {**cfg.model.params, **params}, **({"seed": seed} if seed is not None else {})}
    )
    return cfg.model_copy(update={"model": model})


@pytest.fixture
def cfg() -> PipelineConfig:
    loaded = load_config(ROOT / "configs" / "pipeline.yaml")
    data = loaded.data.model_copy(
        update={"source": FIXTURES / "customers.csv", "score_source": FIXTURES / "customers_to_score.csv"}
    )
    return loaded.model_copy(update={"data": data})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # A throwaway MLflow store and data folder per test: no test sees another's runs or champion.
    return Settings(
        mlflow_tracking_uri=(tmp_path / "mlruns").as_uri(),
        mlflow_experiment="test",
        data_dir=tmp_path / "data",
        ml_model_card_dir=tmp_path / "cards",
    )
