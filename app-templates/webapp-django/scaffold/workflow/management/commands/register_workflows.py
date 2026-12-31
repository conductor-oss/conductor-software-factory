"""`manage.py register_workflows`: registers workflows/*.json and workflows/tasks/*.json on Conductor."""

import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from workflow.conductor import ConductorClient


def _definitions(directory: Path) -> list[Path]:
    # Git omits empty directories. A broken path or read error must still surface.
    try:
        return sorted(p for p in directory.iterdir() if p.name.endswith(".json"))
    except FileNotFoundError:
        return []


class Command(BaseCommand):
    help = "Register this app's Conductor workflow and task definitions."

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.CONDUCTOR_SERVER_URL:
            raise CommandError("CONDUCTOR_SERVER_URL is not set: name the Conductor server to register on")
        folder = settings.BASE_DIR / "workflows"
        client = ConductorClient(settings.CONDUCTOR_SERVER_URL)
        tasks = [json.loads(p.read_text()) for p in _definitions(folder / "tasks")]
        if tasks:
            client.register_tasks(tasks)
        for path in _definitions(folder):
            client.register_workflow(json.loads(path.read_text()))
            self.stdout.write(f"registered {path.stem}")
