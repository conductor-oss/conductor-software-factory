"""Liveness and readiness: /healthz while the process runs, /readyz only while the database answers."""

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.errors import problem

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", response_model=None)
def readyz(request: Request) -> dict[str, str] | JSONResponse:
    try:
        request.app.state.ping()
    except Exception:
        log.warning("database not ready", exc_info=True)
        return problem(503, "the database does not answer", request)
    return {"status": "ready"}
