from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

from pipeline import storage
from pipeline.stages import load


def _frame(n: int) -> pl.DataFrame:
    return pl.DataFrame({"x": list(range(n))}, schema={"x": pl.Int64})


def test_a_rerun_of_a_date_replaces_its_partition_whole(tmp_path: Path) -> None:
    table = tmp_path / "t"
    load(_frame(3), table, "2026-01-15", "run-a")
    partition = load(_frame(2), table, "2026-01-15", "run-b")
    assert sorted(p.name for p in table.iterdir()) == ["date=2026-01-15"], "no staging or retired folder is left"
    assert sorted(p.name for p in partition.iterdir()) == [storage.PART]
    assert_frame_equal(pl.read_parquet(partition / storage.PART), _frame(2))


def test_a_retried_attempt_starts_over_from_a_half_written_staging_folder(tmp_path: Path) -> None:
    table = tmp_path / "t"
    torn = table / ".staging-date=2026-01-15-run-a"
    torn.mkdir(parents=True)
    (torn / "part-9.parquet").write_bytes(b"torn")
    partition = load(_frame(1), table, "2026-01-15", "run-a")
    assert sorted(p.name for p in partition.iterdir()) == [storage.PART]
    assert not torn.exists()


def test_dates_are_separate_partitions(tmp_path: Path) -> None:
    table = tmp_path / "t"
    load(_frame(1), table, "2026-01-15", "r")
    load(_frame(1), table, "2026-01-16", "r")
    assert sorted(p.name for p in table.iterdir()) == ["date=2026-01-15", "date=2026-01-16"]
