"""Batch prediction: the champion's churn probability for each row to score."""

from __future__ import annotations

from typing import Any

import polars as pl

from mlpipeline.config import PipelineConfig
from mlpipeline.stages.evaluate import THRESHOLD
from mlpipeline.stages.features import matrix


def predict(model: Any, features: pl.DataFrame, cfg: PipelineConfig, model_version: str) -> pl.DataFrame:
    proba = model.predict_proba(matrix(features, cfg.features))[:, 1]
    return pl.DataFrame(
        {
            cfg.data.id_column: features[cfg.data.id_column],
            "churn_probability": pl.Series(proba, dtype=pl.Float64),
            "churn_predicted": pl.Series(proba >= THRESHOLD, dtype=pl.Boolean),
            "model_version": pl.Series([model_version] * features.height, dtype=pl.String),
        }
    )
