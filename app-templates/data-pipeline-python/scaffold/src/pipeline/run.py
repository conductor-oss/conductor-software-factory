"""The local runner: the workflow's steps in its order, without a Conductor server.

    uv run python -m pipeline.run --date 2026-01-15
    PIPELINE_SOURCE_DIR=tests/fixtures/orders PIPELINE_MAX_REJECT_RATIO=0.5 \
        uv run python -m pipeline.run --date 2026-01-15

It prints what the workflow would return: the published partition, its row count and the run's manifest.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid

from pipeline import flow
from pipeline.config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pipeline.run", description=__doc__.splitlines()[0])
    parser.add_argument("--date", required=True, help="the run date, YYYY-MM-DD")
    parser.add_argument("--run-id", default="", help="the run's id (default: a new one)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    result = flow.run_all(Settings.from_env(), args.date, args.run_id or f"local-{uuid.uuid4().hex[:12]}")
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
