"""The status page: what the pipeline last published, read from the run manifests (`python -m pipeline.status`).

    GET /         the latest run of every date: its manifest (inputs, rows per stage, outputs with their hashes)
    GET /healthz  200 while the process runs

It only reads the warehouse; it never runs a stage. Runs are started by the local runner or the Conductor workflow.
"""

from __future__ import annotations

import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pipeline import storage
from pipeline.config import Settings

log = logging.getLogger(__name__)


def latest_runs(data_dir: Path) -> list[dict[str, Any]]:
    """The newest manifest of each published date, newest date first."""
    root = data_dir / storage.WAREHOUSE / storage.MANIFESTS
    runs = []
    for folder in sorted(root.glob("date=*"), reverse=True):
        manifests = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if manifests:
            runs.append(json.loads(manifests[0].read_text(encoding="utf-8")))
    return runs


def handler_for(data_dir: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
            if self.path == "/healthz":
                self._json(HTTPStatus.OK, {"status": "ok"})
            elif self.path == "/":
                self._json(HTTPStatus.OK, {"pipeline": "daily_orders", "runs": latest_runs(data_dir)})
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": f"no page {self.path}"})

        def _json(self, status: HTTPStatus, body: dict[str, Any]) -> None:
            data = json.dumps(body, indent=2).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - http.server's signature
            log.info("%s %s", self.address_string(), format % args)

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    server = ThreadingHTTPServer((settings.status_host, settings.status_port), handler_for(settings.data_dir))
    log.info("status page on http://%s:%d/ over %s", settings.status_host, settings.status_port, settings.data_dir)
    server.serve_forever()


if __name__ == "__main__":
    main()
