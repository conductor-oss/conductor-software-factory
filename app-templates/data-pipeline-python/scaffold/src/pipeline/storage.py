"""Where the pipeline's files live, and how a partition is published.

Layout under the data folder (DATA_DIR):

* ``work/<runId>/<step>.parquet``: what one step hands the next; removed when the run is loaded.
* ``warehouse/<table>/date=YYYY-MM-DD/part-0.parquet``: the published partitions.
* ``warehouse/_manifests/date=YYYY-MM-DD/<runId>.json``: one manifest per run.

A partition is written into a hidden staging folder and renamed into place, so a reader (DuckDB's
``date=*`` glob, a downstream job) sees the old partition or the new one, never a half-written one.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import polars as pl

PART = "part-0.parquet"
WAREHOUSE = "warehouse"
MANIFESTS = "_manifests"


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
    path = data_dir / "work" / run_id / f"{step}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def table_dir(data_dir: Path, table: str) -> Path:
    return data_dir / WAREHOUSE / table


def manifest_file(data_dir: Path, run_date: str, run_id: str) -> Path:
    return data_dir / WAREHOUSE / MANIFESTS / f"date={run_date}" / f"{run_id}.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_parquet(frame: pl.DataFrame, path: Path) -> Path:
    """``frame`` as Parquet at ``path``, written beside it first and renamed, so a retried step never reads a torn
    file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    frame.write_parquet(tmp, compression="zstd", statistics=True)
    os.replace(tmp, path)
    return path


def read_parquet(path: Path) -> pl.DataFrame:
    return pl.read_parquet(path)


def write_text(path: Path, text: str) -> Path:
    """``text`` at ``path``, atomically (write beside, then rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def publish_partition(table: Path, run_date: str, run_id: str, write: Callable[[Path], object]) -> Path:
    """Write a date partition of ``table`` with ``write(folder)`` and put it in place of the one there.

    ``write`` fills a staging folder; the staging folder is then renamed to ``date=<run_date>``. An existing
    partition is first renamed aside and removed after the swap, so the date always has exactly one complete
    partition. A retried attempt of the same run starts its staging folder over.
    """
    final = table / f"date={run_date}"
    staging = table / f".staging-date={run_date}-{run_id}"
    retired = table / f".retired-date={run_date}-{run_id}"
    for leftover in (staging, retired):
        if leftover.exists():
            shutil.rmtree(leftover)
    staging.mkdir(parents=True)
    write(staging)
    if final.exists():
        final.rename(retired)
        staging.rename(final)
        shutil.rmtree(retired)
    else:
        staging.rename(final)
    return final


def remove_work(data_dir: Path, run_id: str) -> None:
    shutil.rmtree(data_dir / "work" / run_id, ignore_errors=True)
