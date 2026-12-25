"""gunicorn's settings, from the environment. gunicorn loads this file from the working folder."""

import os
from typing import Any

wsgi_app = "config.wsgi:application"
# HOST: start.sh listens on 127.0.0.1, the image on every interface.
bind = f"{os.environ.get('HOST', '0.0.0.0')}:{os.environ.get('WEB_PORT', '18120')}"  # noqa: S104
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
# 0: a request runs until it finishes; no worker is killed for a slow request (the rule: no hidden deadlines).
# Work longer than a request is a Conductor workflow, not a long request.
timeout = 0
# Requests are logged by config.middleware.RequestLogMiddleware as JSON, so gunicorn's own access log is off.
accesslog = None
logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "config.logs.JsonFormatter"}},
    "handlers": {"stdout": {"class": "logging.StreamHandler", "formatter": "json", "stream": "ext://sys.stdout"}},
    "root": {"handlers": ["stdout"], "level": os.environ.get("LOG_LEVEL", "INFO").upper()},
    "loggers": {"gunicorn.error": {"handlers": [], "propagate": True}},
}


def on_starting(server: Any) -> None:
    """The master applies the migrations once, before any worker serves: SQLite's file is created on first start."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
    import django
    from django.core.management import call_command
    from django.db import connections

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)
    connections.close_all()  # the workers open their own
