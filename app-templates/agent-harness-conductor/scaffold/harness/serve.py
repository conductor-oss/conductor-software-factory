"""The harness's process (`python -m harness.serve`, what ./start.sh and the image run).

It answers GET /healthz (200 while the process runs) and GET / (what the harness offers: its tools, workflows and
workers, and whether a Conductor server is named) on AGENT_HOST:AGENT_PORT whether or not a Conductor server is
running. When CONDUCTOR_SERVER_URL is set it also starts every worker in harness/workers.py polling that server, so
the workflows registered there (scripts/register.sh) run; with it unset no worker starts and no workflow runs.
"""
import json
import logging
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from harness import tools, validate
from harness.paths import WORKFLOWS

log = logging.getLogger("harness")


def status(conductor_url: str, workers_running: bool) -> dict:
    """What GET / answers: the harness's tools, workflows and workers, and the Conductor server it polls."""
    return {
        "status": "ok",
        "conductor": conductor_url or None,
        "workersRunning": workers_running,
        "workers": sorted(validate.worker_names()),
        "workflows": sorted(p.stem for p in WORKFLOWS.glob("*.json")),
        "tools": sorted(tools.load_registry()),
        "note": "" if conductor_url else "CONDUCTOR_SERVER_URL is not set: no worker polls and no workflow runs",
    }


def handler_for(state: dict) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the standard library's name
            if self.path == "/healthz":
                self._json(200, {"status": "ok"})
            elif self.path == "/":
                self._json(200, status(state["conductor"], state["workers"] is not None))
            else:
                self._json(404, {"error": f"no route {self.path}"})

        def _json(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt: str, *args) -> None:
            log.info("%s %s", self.address_string(), fmt % args)

    return Handler


def start_workers():
    """Every worker of harness/workers.py, polling CONDUCTOR_SERVER_URL in processes of their own."""
    from conductor.client.automator.task_handler import TaskHandler
    from conductor.client.configuration.configuration import Configuration

    handler = TaskHandler(configuration=Configuration(), scan_for_annotated_workers=True,
                          import_modules=["harness.workers"])
    handler.start_processes()
    return handler


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=os.environ.get("LOG_LEVEL", "INFO"))
    host = os.environ.get("AGENT_HOST", "127.0.0.1")
    port = int(os.environ.get("AGENT_PORT", "18160"))
    conductor = os.environ.get("CONDUCTOR_SERVER_URL", "")
    state: dict = {"conductor": conductor, "workers": None}
    if conductor:
        state["workers"] = start_workers()
        log.info("workers polling %s", conductor)
    else:
        log.info("CONDUCTOR_SERVER_URL is not set: no worker started; the workflows run once it is")
    server = ThreadingHTTPServer((host, port), handler_for(state))

    def stop(*_: object) -> None:
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    log.info("listening on http://%s:%d", host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if state["workers"] is not None:
            state["workers"].stop_processes()


if __name__ == "__main__":
    main()
