import json
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from pipeline import flow, queries, run, storage
from pipeline.config import Settings
from tests.conftest import FIXTURES, RUN_DATE


def test_a_run_publishes_the_dates_partitions_and_a_manifest_that_traces_them(settings: Settings) -> None:
    result = flow.run_all(settings, RUN_DATE, "run-1")
    partition = Path(result["partition"])
    assert partition == storage.table_dir(settings.data_dir, "daily_revenue") / f"date={RUN_DATE}"
    assert result["rows"] == 4
    manifest = json.loads(Path(result["manifest"]).read_text())
    source = FIXTURES / "orders" / f"orders_{RUN_DATE}.csv"
    assert manifest["inputs"] == [{"path": str(source), "sha256": storage.sha256(source), "rows": 16}]
    assert manifest["stages"]["validate"] == {"valid": 11, "rejected": 5}
    assert [(o["table"], o["rows"]) for o in manifest["outputs"]] == [("daily_revenue", 4), ("rejected_orders", 5)]
    assert manifest["outputs"][0]["sha256"] == storage.sha256(partition / storage.PART)
    assert not (settings.data_dir / "work" / "run-1").exists(), "the files between steps are removed"


def test_a_rerun_of_the_same_date_publishes_the_same_data_in_one_partition(settings: Settings) -> None:
    first = flow.run_all(settings, RUN_DATE, "run-1")
    before = pl.read_parquet(Path(first["partition"]) / storage.PART)
    second = flow.run_all(settings, RUN_DATE, "run-2")
    assert second["partition"] == first["partition"]
    assert_frame_equal(pl.read_parquet(Path(second["partition"]) / storage.PART), before)
    manifests = settings.data_dir / "warehouse" / "_manifests" / f"date={RUN_DATE}"
    assert sorted(p.name for p in manifests.iterdir()) == ["run-1.json", "run-2.json"]


def test_duckdb_reads_the_published_partitions(settings: Settings) -> None:
    flow.run_all(settings, RUN_DATE, "run-1")
    totals = queries.net_revenue_by_currency(settings.data_dir, RUN_DATE, RUN_DATE)
    assert totals.rows() == [("EUR", 9700, 4), ("GBP", 3100, 1), ("USD", 11600, 3)]


def test_the_local_runner_runs_the_pipeline_for_a_date(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PIPELINE_SOURCE_DIR", str(settings.source_dir))
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("PIPELINE_MAX_REJECT_RATIO", "0.5")
    assert run.main(["--date", RUN_DATE, "--run-id", "local-1"]) == 0
    assert json.loads(capsys.readouterr().out)["rows"] == 4


def test_a_run_date_that_is_not_an_iso_date_is_refused(settings: Settings) -> None:
    with pytest.raises(ValueError, match="not an ISO date"):
        flow.extract_step(settings, "15/01/2026", "run-1")
