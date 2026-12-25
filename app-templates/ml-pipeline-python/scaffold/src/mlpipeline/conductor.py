"""The Conductor client: starts the pipeline's workflow (a run, or a schedule's tick).

    uv run python -m mlpipeline.conductor --date 2026-01-15 [--config configs/pipeline.yaml]

The workflow is started unversioned, so the server runs the version registered (always 1).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

WORKFLOW = "ml_pipeline"


def server_url() -> str:
    url = os.environ.get("CONDUCTOR_SERVER_URL", "").rstrip("/")
    if not url:
        raise ValueError("set CONDUCTOR_SERVER_URL, e.g. http://localhost:8080/api")
    return url


def start(run_date: str, config: str = "", url: str | None = None) -> str:
    """Start the workflow; the new execution's id."""
    body = json.dumps({"runDate": run_date, "config": config}).encode()
    request = urllib.request.Request(
        f"{url or server_url()}/workflow/{WORKFLOW}",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/plain"},
    )
    with urllib.request.urlopen(request) as response:
        return str(response.read().decode().strip().strip('"'))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mlpipeline.conductor")
    parser.add_argument("--date", required=True, help="the run date, YYYY-MM-DD")
    parser.add_argument("--config", default="", help="the config file the workers read (default: their ML_CONFIG)")
    args = parser.parse_args(argv)
    sys.stdout.write(json.dumps({"workflowId": start(args.date, args.config)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
