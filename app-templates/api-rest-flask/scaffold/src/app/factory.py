"""create_app(): the Flask app factory. It wires every layer and registers the blueprints."""

from collections.abc import Callable

from flask import Flask

from app import errors
from app.api import health, install_request_log, notes
from app.db import Database
from app.domain.notes import NoteRepository, NoteService, WorkflowStarter
from app.persistence.notes import SqlNoteRepository
from app.settings import Settings
from app.workflow.conductor import ConductorClient


def create_app(
    settings: Settings | None = None,
    *,
    repository: NoteRepository | None = None,
    workflows: WorkflowStarter | None = None,
    ping: Callable[[], None] | None = None,
) -> Flask:
    """The app with every blueprint. Tests pass a repository, a workflow starter and a ping, and need no network."""
    if repository is None or workflows is None or ping is None:
        settings = settings or Settings()
        db = Database(settings.database())
        repository = repository or SqlNoteRepository(db)
        workflows = workflows or ConductorClient(settings.conductor_server_url)
        ping = ping or db.ping
    app = Flask(__name__)
    app.extensions["notes"] = NoteService(repository, workflows)
    app.extensions["ping"] = ping
    errors.install(app)
    install_request_log(app)
    app.register_blueprint(health.bp)
    app.register_blueprint(notes.bp, url_prefix="/api/v1")
    return app
