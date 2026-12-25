"""The local runner: the workflow's steps in its order, the gate included, without a Conductor server.

    uv run python -m mlpipeline.run --date 2026-01-15
    uv run python -m mlpipeline.run --date 2026-01-15 --config configs/pipeline.yaml

It prints what the workflow would return: the gate's decision and reasons, the metrics, the registered version and
model card (when registered), and the predictions partition.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid

from mlpipeline import flow
from mlpipeline.config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mlpipeline.run")
    parser.add_argument("--date", required=True, help="the run date (the predictions partition), YYYY-MM-DD")
    parser.add_argument("--config", default="", help="the config file (default: ML_CONFIG)")
    parser.add_argument("--run-id", default="", help="the run's id (default: a new one)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = Settings()
    result = flow.run_all(
        settings, flow.config(settings, args.config), args.date, args.run_id or f"local-{uuid.uuid4().hex[:12]}"
    )
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
