"""The pipeline's config (configs/*.yaml, typed) and the deployment's settings (the environment).

The config says what is trained and how it is judged; the settings say where things live. A config file with a
key these models do not know is refused, so a typo never silently falls back to a default.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal, get_args

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Metric = Literal["roc_auc", "f1", "accuracy", "precision", "recall"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DataConfig(_Strict):
    source: Path
    score_source: Path
    id_column: str = "customer_id"
    label: str = "churned"
    test_pct: int = Field(default=25, ge=5, le=50)


class FeatureConfig(_Strict):
    numeric: list[str]
    categorical: dict[str, list[str]] = Field(default_factory=dict)


class ModelConfig(_Strict):
    estimator: Literal["random_forest", "logistic_regression"] = "random_forest"
    seed: int
    params: dict[str, int | float | str | bool | None] = Field(default_factory=dict)


class GateConfig(_Strict):
    primary_metric: Metric = "roc_auc"
    min_improvement: float = Field(default=0.0, ge=0.0)
    thresholds: dict[str, float]

    @field_validator("thresholds")
    @classmethod
    def _known_metrics(cls, value: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(value) - set(get_args(Metric)))
        if unknown:
            raise ValueError(f"unknown metrics {unknown}: the evaluation measures {list(get_args(Metric))}")
        return value


class RegistryConfig(_Strict):
    model_name: str
    alias: str = "champion"


class PipelineConfig(_Strict):
    data: DataConfig
    features: FeatureConfig
    model: ModelConfig
    gate: GateConfig
    registry: RegistryConfig

    def digest(self) -> str:
        """The config's content as a short hash: logged with every run, so two runs can be compared."""
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def load_config(path: Path) -> PipelineConfig:
    with path.open(encoding="utf-8") as fh:
        return PipelineConfig.model_validate(yaml.safe_load(fh))


class Settings(BaseSettings):
    """Where things live, from the environment (every variable is in .env.example)."""

    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    # DATA_DIR: the launch contract's data folder (.run/data locally, a volume in a container). The steps hand each
    # other files under it, predictions are published there, and so are the SQLite store and the model artefacts.
    data_dir: Path = Path(".run/data")
    # The store for MLflow's runs and registry: empty means SQLite in DATA_DIR (mlflow.db), no setup at all.
    # postgres://user:pass@host:port/db: PostgreSQL (through psycopg2). MLFLOW_TRACKING_URI, when set, wins
    # (an MLflow server, http://...).
    database_url: str = ""
    mlflow_tracking_uri: str = ""
    mlflow_experiment: str = "churn"
    ml_config: Path = Path("configs/pipeline.yaml")
    # Where a registered model's card is written: empty means DATA_DIR/model_cards.
    ml_model_card_dir: Path | None = None
    status_host: str = "127.0.0.1"
    status_port: int = 18150

    def tracking_uri(self) -> str:
        """MLFLOW_TRACKING_URI, else DATABASE_URL as MLflow's store, else the SQLite file under DATA_DIR."""
        if self.mlflow_tracking_uri:
            return self.mlflow_tracking_uri
        url = self.database_url
        if url.startswith("postgres://"):
            # SQLAlchemy (MLflow's store) knows only the long scheme; its default driver is psycopg2.
            return "postgresql://" + url.removeprefix("postgres://")
        if url:
            return url
        return f"sqlite:///{(self.data_dir / 'mlflow.db').resolve()}"

    def artifact_location(self) -> str:
        """Where a new experiment keeps its models: under DATA_DIR, beside the store (an MLflow server decides its
        own)."""
        return (self.data_dir / "mlartifacts").resolve().as_uri()

    def card_dir(self) -> Path:
        return self.ml_model_card_dir or self.data_dir / "model_cards"
