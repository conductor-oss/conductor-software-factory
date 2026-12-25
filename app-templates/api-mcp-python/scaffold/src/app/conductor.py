"""The Conductor client: a tool whose work takes longer than a call starts a workflow and reports on it."""

import os

import httpx


def _base() -> str:
    url = os.environ.get("CONDUCTOR_SERVER_URL", "")
    if not url:
        raise ValueError("CONDUCTOR_SERVER_URL is not set (see .env.example)")
    return url.rstrip("/")


def start_workflow(name: str, workflow_input: dict) -> str:
    """Start workflow ``name`` with ``workflow_input``; returns its id."""
    res = httpx.post(f"{_base()}/workflow", json={"name": name, "input": workflow_input})
    res.raise_for_status()
    return res.text.strip('"')


def workflow_status(workflow_id: str) -> dict:
    """The workflow's status and output."""
    res = httpx.get(f"{_base()}/workflow/{workflow_id}", params={"includeTasks": "false"})
    res.raise_for_status()
    body = res.json()
    return {"status": body.get("status"), "output": body.get("output") or {}}
