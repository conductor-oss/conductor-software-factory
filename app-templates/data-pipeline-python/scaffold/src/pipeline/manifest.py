"""The run manifest: what a run read, what each stage did with it, and what it published.

One JSON file per run, ``warehouse/_manifests/date=YYYY-MM-DD/<runId>.json``. Every input and output is named
with its sha256, so a partition can be traced to the exact source bytes that made it, and a rerun of the same date
on the same source can be shown to publish the same data.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pipeline import __version__, contracts, storage

PIPELINE = "daily_orders"


def build(
    run_id: str,
    run_date: str,
    inputs: Sequence[Mapping[str, Any]],
    stages: Mapping[str, Mapping[str, Any]],
    outputs: Sequence[Mapping[str, Any]],
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    return {
        "pipeline": PIPELINE,
        "version": __version__,
        "contractsVersion": contracts.CONTRACTS_VERSION,
        "runId": run_id,
        "runDate": run_date,
        "writtenAt": (now or dt.datetime.now(dt.UTC)).isoformat(),
        "inputs": [dict(i) for i in inputs],
        "stages": {name: dict(summary) for name, summary in stages.items()},
        "outputs": [dict(o) for o in outputs],
    }


def write(data_dir: Path, manifest: Mapping[str, Any]) -> Path:
    path = storage.manifest_file(data_dir, str(manifest["runDate"]), str(manifest["runId"]))
    return storage.write_text(path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def output(table: str, partition: Path, rows: int) -> dict[str, Any]:
    part = partition / storage.PART
    return {"table": table, "partition": str(partition), "rows": rows, "sha256": storage.sha256(part)}
