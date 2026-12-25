"""Where the pipeline's files live under DATA_DIR.

* ``work/<runId>/<step>.parquet``: what one step hands the next.
* ``predictions/date=YYYY-MM-DD/part-0.parquet``: the batch predictions, published by write-then-rename, so a
  rerun of a date replaces its partition whole and a reader never sees it half written.

Models are not files here: they live in MLflow, and the steps hand each other MLflow URIs.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import shutil
from pathlib import Path

import polars as pl

PART = "part-0.parquet"


def run_date(value: str) -> str:
    """``value`` if it is an ISO date (YYYY-MM-DD); a ValueError otherwise."""
    try:
        parsed = dt.date.fromisoformat(value).isoformat()
    except ValueError:
        parsed = ""
    if parsed != value:
        raise ValueError(f"run date {value!r} is not an ISO date (YYYY-MM-DD)")
    return value


def work_file(data_dir: Path, run_id: str, step: str) -> Path:
    return data_dir / "work" / run_id / f"{step}.parquet"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_parquet(frame: pl.DataFrame, path: Path) -> Path:
    """``frame`` as Parquet at ``path``, written beside it and renamed, so a retried step never reads a torn file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    frame.write_parquet(tmp, compression="zstd")
    os.replace(tmp, path)
    return path


def read_parquet(path: Path) -> pl.DataFrame:
    return pl.read_parquet(path)


def write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def publish_partition(table: Path, run_date: str, run_id: str, frame: pl.DataFrame) -> Path:
    """``frame`` as ``table/date=<run_date>/part-0.parquet``, in place of the partition there (write-then-rename)."""
    final = table / f"date={run_date}"
    staging = table / f".staging-date={run_date}-{run_id}"
    retired = table / f".retired-date={run_date}-{run_id}"
    for leftover in (staging, retired):
        if leftover.exists():
            shutil.rmtree(leftover)
    write_parquet(frame, staging / PART)
    if final.exists():
        final.rename(retired)
        staging.rename(final)
        shutil.rmtree(retired)
    else:
        staging.rename(final)
    return final


def remove_work(data_dir: Path, run_id: str) -> None:
    shutil.rmtree(data_dir / "work" / run_id, ignore_errors=True)
