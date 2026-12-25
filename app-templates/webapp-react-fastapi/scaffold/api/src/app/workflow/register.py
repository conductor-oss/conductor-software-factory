"""Registers workflows/*.json and workflows/tasks/*.json on the Conductor server: `app-register-workflows`."""

import json
import os
from pathlib import Path

import httpx

from app.workflow.conductor import ConductorClient

WORKFLOWS = Path(os.environ.get("WORKFLOWS_DIR", "workflows"))


def main() -> None:
    url = os.environ.get("CONDUCTOR_SERVER_URL", "")
    if not url:
        raise SystemExit("set CONDUCTOR_SERVER_URL to the Conductor server's API (http://host:port/api)")
    client = ConductorClient(url)
    try:
        tasks = [json.loads(p.read_text()) for p in sorted((WORKFLOWS / "tasks").glob("*.json"))]
        if tasks:
            client.register_tasks(tasks)
        for path in sorted(WORKFLOWS.glob("*.json")):
            client.register_workflow(json.loads(path.read_text()))
    except httpx.HTTPError as e:
        raise SystemExit(f"could not register {WORKFLOWS}/ on {url}: {e}") from e
