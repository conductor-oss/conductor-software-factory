"""The Conductor client: starts the pipeline's workflow for a date (a run, a schedule's tick or a backfill).

    uv run python -m pipeline.conductor --date 2026-01-15
    uv run python -m pipeline.conductor --date 2026-01-01 --until 2026-01-07   # a backfill: one run per date

The workflow is started unversioned, so the server runs the version registered (always 1).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.request
from typing import Any

WORKFLOW = "daily_orders"


def server_url() -> str:
    url = os.environ.get("CONDUCTOR_SERVER_URL", "").rstrip("/")
    if not url:
        raise ValueError("set CONDUCTOR_SERVER_URL, e.g. http://localhost:8080/api")
    return url


def start(run_date: str, url: str | None = None) -> str:
    """Start the workflow for ``run_date``; the new execution's id."""
    body = json.dumps({"runDate": run_date}).encode()
    request = urllib.request.Request(
        f"{url or server_url()}/workflow/{WORKFLOW}",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/plain"},
    )
    with urllib.request.urlopen(request) as response:
        return str(response.read().decode().strip().strip('"'))


def dates(first: str, last: str) -> list[str]:
    start_day, end_day = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
    if end_day < start_day:
        raise ValueError(f"--until {last} is before --date {first}")
    return [(start_day + dt.timedelta(days=n)).isoformat() for n in range((end_day - start_day).days + 1)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pipeline.conductor")
    parser.add_argument("--date", required=True, help="the run date, YYYY-MM-DD")
    parser.add_argument("--until", default="", help="the last date of a backfill, YYYY-MM-DD")
    args = parser.parse_args(argv)
    started: list[dict[str, Any]] = [
        {"runDate": d, "workflowId": start(d)} for d in dates(args.date, args.until or args.date)
    ]
    sys.stdout.write(json.dumps(started, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
