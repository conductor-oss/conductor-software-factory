"""Feature building: the same columns, in the same order, at training and at prediction.

Categories are one-hot in the order the config lists them; a value the config does not list is all zeros, so a new
category at prediction time never shifts a column.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import polars as pl

from mlpipeline.config import FeatureConfig, PipelineConfig


def feature_names(cfg: FeatureConfig) -> list[str]:
    return [*cfg.numeric, *[f"{col}={cat}" for col, cats in cfg.categorical.items() for cat in cats]]


def build_features(rows: pl.DataFrame, cfg: PipelineConfig) -> pl.DataFrame:
    """The id, the split, the label when there is one, and the feature columns."""
    f, d = cfg.features, cfg.data
    keep = [c for c in (d.id_column, "split", d.label) if c in rows.columns]
    return rows.select(
        *[pl.col(c) for c in keep],
        *[pl.col(c).cast(pl.Float64) for c in f.numeric],
        *[
            (pl.col(col) == cat).cast(pl.Float64).alias(f"{col}={cat}")
            for col, cats in f.categorical.items()
            for cat in cats
        ],
    )


def matrix(features: pl.DataFrame, cfg: FeatureConfig) -> npt.NDArray[np.float64]:
    return features.select(feature_names(cfg)).to_numpy().astype(np.float64)
