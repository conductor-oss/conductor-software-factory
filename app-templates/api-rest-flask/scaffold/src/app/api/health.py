"""Liveness and readiness: /healthz while the process runs, /readyz only while the database answers."""

import logging
from collections.abc import Callable
from typing import cast

from flask import Blueprint, Response, current_app

from app.errors import problem

bp = Blueprint("health", __name__)
log = logging.getLogger(__name__)


@bp.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@bp.get("/readyz")
def readyz() -> dict[str, str] | Response:
    try:
        cast(Callable[[], None], current_app.extensions["ping"])()
    except Exception:
        log.warning("database not ready", exc_info=True)
        return problem(503, "the database does not answer")
    return {"status": "ready"}
