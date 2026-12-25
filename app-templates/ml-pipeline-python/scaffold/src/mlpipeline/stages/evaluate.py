"""Evaluation: the metrics of a model on the held-out (test) split."""

from __future__ import annotations

from typing import Any

import polars as pl
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score, roc_auc_score

from mlpipeline.config import PipelineConfig
from mlpipeline.errors import DataError
from mlpipeline.stages.features import matrix

THRESHOLD = 0.5


def evaluate(model: Any, features: pl.DataFrame, cfg: PipelineConfig) -> dict[str, float]:
    rows = features.filter(pl.col("split") == "test")
    y = rows[cfg.data.label].to_numpy()
    if len(set(y.tolist())) < 2:
        raise DataError(f"the test split has {rows.height} rows and one class: the model cannot be judged")
    proba = model.predict_proba(matrix(rows, cfg.features))[:, 1]
    predicted = (proba >= THRESHOLD).astype(int)
    return {
        "roc_auc": float(roc_auc_score(y, proba)),
        "f1": float(f1_score(y, predicted)),
        "accuracy": float(accuracy_score(y, predicted)),
        "precision": float(precision_score(y, predicted, zero_division=0)),
        "recall": float(recall_score(y, predicted, zero_division=0)),
        "test_rows": float(rows.height),
    }
