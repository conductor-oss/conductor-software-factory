"""Errors as RFC 9457 problem details (application/problem+json), whatever raised them.

The domain raises its own exceptions and knows nothing of HTTP; this module is where they get a status code.
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.domain.notes import InvalidNote, NoteNotFound, WorkflowsUnavailable

PROBLEM = "application/problem+json"
log = logging.getLogger(__name__)


def problem(status: int, detail: str, request: Request, **extra: Any) -> JSONResponse:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
        "instance": request.url.path,
        **extra,
    }
    return JSONResponse(body, status_code=status, media_type=PROBLEM)


def install(app: FastAPI) -> None:
    @app.exception_handler(NoteNotFound)
    async def not_found(request: Request, exc: NoteNotFound) -> JSONResponse:
        return problem(404, str(exc), request)

    @app.exception_handler(InvalidNote)
    async def invalid(request: Request, exc: InvalidNote) -> JSONResponse:
        return problem(422, str(exc), request)

    @app.exception_handler(WorkflowsUnavailable)
    async def no_workflows(request: Request, exc: WorkflowsUnavailable) -> JSONResponse:
        return problem(503, str(exc), request)

    @app.exception_handler(RequestValidationError)
    async def unprocessable(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"location": list(e.get("loc", ())), "message": e.get("msg", "")} for e in exc.errors()]
        return problem(422, "the request is not valid", request, errors=errors)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return problem(exc.status_code, str(exc.detail), request)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", extra={"path": request.url.path})
        return problem(500, "internal error", request)
