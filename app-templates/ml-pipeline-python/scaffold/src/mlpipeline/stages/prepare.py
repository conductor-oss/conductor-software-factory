"""Data prep: the raw rows checked, deduplicated by id, and split into train and test by a stable hash of the id.

The split depends on the id alone, never on row order or a random draw: a customer is in the same split in every
run, so a model is never judged on a row it was trained on, and two runs on the same data judge on the same rows.
"""

from __future__ import annotations

import hashlib
import io

import polars as pl

from mlpipeline.config import PipelineConfig
from mlpipeline.errors import DataError


def read_csv(data: bytes) -> pl.DataFrame:
    """The rows of a CSV file's bytes; the column types are checked by ``prepare``."""
    try:
        return pl.read_csv(io.BytesIO(data))
    except pl.exceptions.PolarsError as e:
        raise DataError(f"the source does not parse as CSV: {e}") from e


def split_of(entity_id: str, test_pct: int) -> str:
    bucket = int(hashlib.sha256(entity_id.encode()).hexdigest()[:8], 16) % 100
    return "test" if bucket < test_pct else "train"


def prepare(raw: pl.DataFrame, cfg: PipelineConfig, labelled: bool = True) -> pl.DataFrame:
    """The rows to learn from (``labelled``) or to score: required columns present and typed, no nulls, one row per
    id, and a ``split`` column."""
    d, f = cfg.data, cfg.features
    required = [d.id_column, *f.numeric, *f.categorical] + ([d.label] if labelled else [])
    missing = [c for c in required if c not in raw.columns]
    if missing:
        raise DataError(f"the source lacks the columns {missing}")
    try:
        typed = raw.select(
            pl.col(d.id_column).cast(pl.String),
            *[pl.col(c).cast(pl.Float64, strict=True) for c in f.numeric],
            *[pl.col(c).cast(pl.String) for c in f.categorical],
            *([pl.col(d.label).cast(pl.Int64, strict=True)] if labelled else []),
        )
    except pl.exceptions.InvalidOperationError as e:
        raise DataError(f"a column does not hold its type: {e}") from e
    rows = typed.drop_nulls().unique(subset=[d.id_column], keep="first", maintain_order=True)
    if labelled:
        labels = set(rows[d.label].unique().to_list())
        if not labels <= {0, 1}:
            raise DataError(f"the label {d.label} must be 0 or 1, found {sorted(labels)}")
    splits = [split_of(str(i), d.test_pct) for i in rows[d.id_column].to_list()]
    return rows.with_columns(pl.Series("split", splits, dtype=pl.String))
