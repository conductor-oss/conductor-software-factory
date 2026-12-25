"""Load: a frame published as one date partition of a table, write-then-rename."""

from __future__ import annotations

from pathlib import Path

import polars as pl

from pipeline import storage


def load(frame: pl.DataFrame, table_dir: Path, run_date: str, run_id: str) -> Path:
    """Publish ``frame`` as ``table_dir/date=<run_date>/part-0.parquet`` and return the partition. A rerun of the same
    date replaces the partition whole (idempotent); a reader never sees it half written."""
    return storage.publish_partition(
        table_dir, run_date, run_id, lambda folder: storage.write_parquet(frame, folder / storage.PART)
    )
