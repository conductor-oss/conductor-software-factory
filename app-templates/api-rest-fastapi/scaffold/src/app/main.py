"""The service: create_app() wires every layer; main() runs it under uvicorn."""

import logging
import time
from collections.abc import Awaitable, Callable

import uvicorn
from fastapi import FastAPI, Request, Response

from app import errors, logs, migrate
from app.api import health, notes
from app.db import Database
from app.domain.notes import NoteRepository, NoteService, WorkflowStarter
from app.persistence.notes import SqlNoteRepository
from app.settings import Settings
from app.workflow.conductor import ConductorClient

log = logging.getLogger("app.access")


def create_app(
    settings: Settings | None = None,
    *,
    repository: NoteRepository | None = None,
    workflows: WorkflowStarter | None = None,
    ping: Callable[[], None] | None = None,
) -> FastAPI:
    """The app with every route. Tests pass a repository, a workflow starter and a ping, and need no network."""
    if repository is None or workflows is None or ping is None:
        settings = settings or Settings()
        db = Database(settings.database())
        repository = repository or SqlNoteRepository(db)
        workflows = workflows or ConductorClient(settings.conductor_server_url)
        ping = ping or db.ping
    app = FastAPI(title="app", version="0.1.0")
    app.state.notes = NoteService(repository, workflows)
    app.state.ping = ping
    errors.install(app)
    app.include_router(health.router)
    app.include_router(notes.router)

    @app.middleware("http")
    async def access_log(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
        return response

    return app


def main() -> None:
    """Applies the migrations not applied yet (a fresh SQLite file is created here), then serves on API_PORT."""
    settings = Settings()
    logs.configure(settings.log_level)
    migrate.apply(settings.database())
    uvicorn.run(create_app(settings), host=settings.host, port=settings.api_port, log_config=None, access_log=False)
