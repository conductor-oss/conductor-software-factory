"""Errors as RFC 9457 problem details (application/problem+json), whatever raised them.

The domain raises its own exceptions and knows nothing of HTTP; this module is where they get a status code.
"""

import logging
from http import HTTPStatus
from typing import Any

from flask import Flask, Response, jsonify, request
from pydantic import ValidationError
from werkzeug.exceptions import HTTPException

from app.domain.notes import InvalidNote, NoteNotFound, WorkflowsUnavailable

PROBLEM = "application/problem+json"
log = logging.getLogger(__name__)


def problem(status: int, detail: str, **extra: Any) -> Response:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
        "instance": request.path,
        **extra,
    }
    response = jsonify(body)
    response.status_code = status
    response.mimetype = PROBLEM
    return response


def not_found(exc: NoteNotFound) -> Response:
    return problem(404, str(exc))


def invalid(exc: InvalidNote) -> Response:
    return problem(422, str(exc))


def unavailable(exc: WorkflowsUnavailable) -> Response:
    return problem(503, str(exc))


def unprocessable(exc: ValidationError) -> Response:
    errors = [{"location": list(e["loc"]), "message": e["msg"]} for e in exc.errors()]
    return problem(422, "the request is not valid", errors=errors)


def http_error(exc: HTTPException) -> Response:
    return problem(exc.code or 500, exc.description or HTTPStatus(exc.code or 500).phrase)


def unexpected(exc: Exception) -> Response:
    log.exception("unhandled error", extra={"path": request.path})
    return problem(500, "internal error")


def install(app: Flask) -> None:
    app.register_error_handler(NoteNotFound, not_found)
    app.register_error_handler(InvalidNote, invalid)
    app.register_error_handler(WorkflowsUnavailable, unavailable)
    app.register_error_handler(ValidationError, unprocessable)
    app.register_error_handler(HTTPException, http_error)
    app.register_error_handler(Exception, unexpected)
