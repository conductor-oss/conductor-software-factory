"""The status page: the champion model and the published predictions (`python -m mlpipeline.status`).

    GET /         the champion (version and metrics, from the MLflow registry), its model cards and every
                  predictions partition
    GET /healthz  200 while the process runs

It only reads; it never trains or scores. Runs are started by the local runner or the Conductor workflow.
"""

from __future__ import annotations

import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from mlpipeline import flow, registry
from mlpipeline.config import Settings

log = logging.getLogger(__name__)


def summary(settings: Settings) -> dict[str, Any]:
    cfg = flow.config(settings, "")
    current = registry.champion(settings, cfg.registry.model_name, cfg.registry.alias)
    predictions = sorted(p.name.removeprefix("date=") for p in (settings.data_dir / "predictions").glob("date=*"))
    return {
        "model": cfg.registry.model_name,
        "champion": {"version": current[0], "metrics": current[1]} if current else None,
        "modelCards": sorted(p.name for p in settings.card_dir().glob("*.md")),
        "predictions": predictions,
    }


def handler_for(settings: Settings) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
            if self.path == "/healthz":
                self._json(HTTPStatus.OK, {"status": "ok"})
            elif self.path == "/":
                self._json(HTTPStatus.OK, summary(settings))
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
    settings = Settings()
    server = ThreadingHTTPServer((settings.status_host, settings.status_port), handler_for(settings))
    log.info("status page on http://%s:%d/ over %s", settings.status_host, settings.status_port, settings.data_dir)
    server.serve_forever()


if __name__ == "__main__":
    main()
