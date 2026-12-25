"""gunicorn's settings, read from the environment through Settings. gunicorn loads this file from the working folder."""

from typing import Any

from app import logs, migrate
from app.settings import Settings

_settings = Settings()

wsgi_app = "app.wsgi:app"
bind = f"{_settings.host}:{_settings.api_port}"
workers = _settings.web_concurrency
# 0: a request runs until it finishes; no worker is killed for a slow request (the rule: no hidden deadlines).
# Work longer than a request is a Conductor workflow, not a long request.
timeout = 0
# Requests are logged by the app as JSON (app.api.log_request), so gunicorn's own access log is off.
accesslog = None
logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "app.logs.JsonFormatter"}},
    "handlers": {"stdout": {"class": "logging.StreamHandler", "formatter": "json", "stream": "ext://sys.stdout"}},
    "root": {"handlers": ["stdout"], "level": _settings.log_level.upper()},
    "loggers": {"gunicorn.error": {"handlers": [], "propagate": True}},
}


def on_starting(server: Any) -> None:
    """The master applies the migrations once, before any worker serves: SQLite's file is created on first start."""
    logs.configure(_settings.log_level)
    migrate.apply(_settings.database())
