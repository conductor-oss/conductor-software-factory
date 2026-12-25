"""The Conductor client: start a workflow, read its status, register definitions (CONDUCTOR_SERVER_URL, .../api)."""

from typing import Any

import httpx

from app.domain.notes import WorkflowsUnavailable


class ConductorClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None) -> None:
        # An empty base URL: no Conductor server is configured; the app runs and starting a workflow says so.
        self.configured = bool(base_url)
        # timeout=None: a call runs until the server answers (the repository's rule: no hidden deadlines).
        self._http = httpx.Client(base_url=base_url.rstrip("/"), transport=transport, timeout=None)  # noqa: S113

    def start(self, name: str, workflow_input: dict[str, object], correlation_id: str | None = None) -> str:
        """Starts workflow `name` (the registered version) and returns its id."""
        if not self.configured:
            raise WorkflowsUnavailable("no Conductor server is configured: set CONDUCTOR_SERVER_URL")
        body: dict[str, Any] = {"name": name, "input": workflow_input}
        if correlation_id:
            body["correlationId"] = correlation_id
        res = self._http.post("/workflow", json=body)
        res.raise_for_status()
        return res.text.strip('"')

    def status(self, workflow_id: str) -> dict[str, Any]:
        res = self._http.get(f"/workflow/{workflow_id}", params={"includeTasks": "false"})
        res.raise_for_status()
        data = res.json()
        return {"status": data.get("status"), "output": data.get("output") or {}}

    def register_tasks(self, definitions: list[dict[str, Any]]) -> None:
        self._http.post("/metadata/taskdefs", json=definitions).raise_for_status()

    def register_workflow(self, definition: dict[str, Any]) -> None:
        self._http.put("/metadata/workflow", json=[definition]).raise_for_status()
