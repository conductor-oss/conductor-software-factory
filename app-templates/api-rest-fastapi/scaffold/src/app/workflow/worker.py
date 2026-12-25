"""The Conductor worker: runs this app's tasks (`app-worker`). A task is a thin call into the domain."""

import os

from conductor.client.automator.task_handler import TaskHandler
from conductor.client.configuration.configuration import Configuration
from conductor.client.worker.worker import Worker

from app import logs
from app.domain.notes import count_words


def note_word_count(body: str) -> dict[str, int]:
    """Task `note_word_count` of workflow `note_digest`: the number of words in the note's body."""
    return {"words": count_words(body or "")}


WORKERS = {"note_word_count": note_word_count}


def main() -> None:
    logs.configure(os.environ.get("LOG_LEVEL", "INFO"))
    # Configuration reads CONDUCTOR_SERVER_URL (and CONDUCTOR_AUTH_KEY / CONDUCTOR_AUTH_SECRET when set).
    handler = TaskHandler(
        workers=[Worker(task_definition_name=name, execute_function=fn) for name, fn in WORKERS.items()],
        configuration=Configuration(),
        scan_for_annotated_workers=False,
    )
    handler.start_processes()
    handler.join_processes()
