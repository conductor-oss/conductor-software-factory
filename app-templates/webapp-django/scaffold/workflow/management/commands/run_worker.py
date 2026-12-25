"""`manage.py run_worker`: polls Conductor for this app's tasks and runs them (workflow/worker.py)."""

from typing import Any

from conductor.client.automator.task_handler import TaskHandler
from conductor.client.configuration.configuration import Configuration
from conductor.client.worker.worker import Worker
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from workflow.worker import WORKERS


class Command(BaseCommand):
    help = "Run the Conductor worker for this app's tasks."

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.CONDUCTOR_SERVER_URL:
            raise CommandError("CONDUCTOR_SERVER_URL is not set: name the Conductor server whose tasks to run")
        # CONDUCTOR_AUTH_KEY / CONDUCTOR_AUTH_SECRET are read by Configuration when set.
        handler = TaskHandler(
            workers=[Worker(task_definition_name=name, execute_function=fn) for name, fn in WORKERS.items()],
            configuration=Configuration(server_api_url=settings.CONDUCTOR_SERVER_URL),
            scan_for_annotated_workers=False,
        )
        handler.start_processes()
        handler.join_processes()
