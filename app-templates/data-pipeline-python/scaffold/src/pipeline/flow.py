"""The steps: each stage over files, as the workflow runs them and the local runner chains them.

A step reads its input Parquet, runs its stage, writes its output Parquet under ``work/<runId>/`` and returns a
small summary (paths and counts), which is what a Conductor task returns: data travels as files, never in a
workflow payload. ``run_all`` is the workflow's order, for a run without a server.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from pipeline import manifest, storage
from pipeline.config import Settings
from pipeline.stages import extract, load, transform, validate

log = logging.getLogger(__name__)

REVENUE_TABLE = "daily_revenue"
REJECTED_TABLE = "rejected_orders"


def source_file(settings: Settings, run_date: str) -> Path:
    return settings.source_dir / f"orders_{run_date}.csv"


def extract_step(settings: Settings, run_date: str, run_id: str) -> dict[str, Any]:
    run_date = storage.run_date(run_date)
    source = source_file(settings, run_date)
    data = source.read_bytes()
    raw = extract(data)
    out = storage.write_parquet(raw, storage.work_file(settings.data_dir, run_id, "extract"))
    log.info("extract run=%s date=%s rows=%d source=%s", run_id, run_date, raw.height, source)
    return {
        "path": str(out),
        "rows": raw.height,
        "input": {"path": str(source), "sha256": storage.sha256(source), "rows": raw.height},
    }


def validate_step(settings: Settings, run_date: str, run_id: str, path: str) -> dict[str, Any]:
    run_date = storage.run_date(run_date)
    valid, rejected = validate(storage.read_parquet(Path(path)), run_date, settings.max_reject_ratio)
    out = storage.write_parquet(valid, storage.work_file(settings.data_dir, run_id, "validate"))
    rejected_path = storage.write_parquet(rejected, storage.work_file(settings.data_dir, run_id, "rejected"))
    log.info("validate run=%s valid=%d rejected=%d", run_id, valid.height, rejected.height)
    return {"path": str(out), "rejectedPath": str(rejected_path), "valid": valid.height, "rejected": rejected.height}


def transform_step(settings: Settings, run_id: str, path: str) -> dict[str, Any]:
    revenue = transform(storage.read_parquet(Path(path)))
    out = storage.write_parquet(revenue, storage.work_file(settings.data_dir, run_id, "transform"))
    log.info("transform run=%s rows=%d", run_id, revenue.height)
    return {"path": str(out), "rows": revenue.height}


def load_step(
    settings: Settings,
    run_date: str,
    run_id: str,
    path: str,
    rejected_path: str,
    stages: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Publish the revenue and the rejected rows as the date's partitions, write the manifest, drop the work files."""
    run_date = storage.run_date(run_date)
    revenue = storage.read_parquet(Path(path))
    rejected = storage.read_parquet(Path(rejected_path))
    outputs = []
    for table, frame in ((REVENUE_TABLE, revenue), (REJECTED_TABLE, rejected)):
        partition = load(frame, storage.table_dir(settings.data_dir, table), run_date, run_id)
        outputs.append(manifest.output(table, partition, frame.height))
    inputs = [stages["extract"]["input"]] if "input" in stages.get("extract", {}) else []
    summaries = {
        name: {k: v for k, v in summary.items() if k not in ("path", "rejectedPath", "input")}
        for name, summary in stages.items()
    }
    summaries["load"] = {"rows": revenue.height}
    written = manifest.write(settings.data_dir, manifest.build(run_id, run_date, inputs, summaries, outputs))
    storage.remove_work(settings.data_dir, run_id)
    log.info("load run=%s date=%s partition=%s manifest=%s", run_id, run_date, outputs[0]["partition"], written)
    return {"partition": outputs[0]["partition"], "rows": revenue.height, "manifest": str(written)}


def run_all(settings: Settings, run_date: str, run_id: str) -> dict[str, Any]:
    """Every step in the workflow's order (workflows/daily_orders.json), for a run without a Conductor server."""
    extracted = extract_step(settings, run_date, run_id)
    validated = validate_step(settings, run_date, run_id, extracted["path"])
    transformed = transform_step(settings, run_id, validated["path"])
    stages = {"extract": extracted, "validate": validated, "transform": transformed}
    return load_step(settings, run_date, run_id, transformed["path"], validated["rejectedPath"], stages)
