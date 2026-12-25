"""Training: the configured estimator, fitted on the train split under the config's seed."""

from __future__ import annotations

from typing import Any

import polars as pl
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression

from mlpipeline import seeds
from mlpipeline.config import ModelConfig, PipelineConfig
from mlpipeline.errors import DataError
from mlpipeline.stages.features import matrix


def make_estimator(cfg: ModelConfig) -> Any:
    params = dict(cfg.params)
    if cfg.estimator == "random_forest":
        # One job: the trees are the same for a seed however many cores the worker has.
        return RandomForestClassifier(random_state=cfg.seed, n_jobs=1, **params)
    return LogisticRegression(random_state=cfg.seed, max_iter=1000, **params)


def train(features: pl.DataFrame, cfg: PipelineConfig) -> Any:
    """A fitted estimator. The same features and config give the same model."""
    seeds.fix(cfg.model.seed)
    rows = features.filter(pl.col("split") == "train")
    y = rows[cfg.data.label].to_numpy()
    if len(set(y.tolist())) < 2:
        raise DataError(f"the train split has {rows.height} rows and one class: nothing to learn")
    model = make_estimator(cfg.model)
    model.fit(matrix(rows, cfg.features), y)
    return model
