"""The HTTP layer: blueprints, request and response models. No SQL and no rules here."""

import logging
import time

from flask import Flask, Response, g, request

log = logging.getLogger("app.access")


def install_request_log(app: Flask) -> None:
    """One JSON log line per request: method, path, status and duration."""

    @app.before_request
    def started() -> None:
        g.started = time.perf_counter()

    @app.after_request
    def log_request(response: Response) -> Response:
        duration = (time.perf_counter() - g.get("started", time.perf_counter())) * 1000
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "duration_ms": round(duration, 1),
            },
        )
        return response
