"""The rules of a note, as plain Python: no Django, no database. Services, forms and the worker call these."""

from typing import Protocol

MAX_TITLE = 200
MAX_BODY = 10_000
DIGEST_WORKFLOW = "note_digest"


class InvalidNote(ValueError):
    pass


class WorkflowsUnavailable(RuntimeError):
    """No workflow server is configured (CONDUCTOR_SERVER_URL is empty): the work cannot be started."""


class WorkflowStarter(Protocol):
    def start(self, name: str, workflow_input: dict[str, object], correlation_id: str | None = None) -> str: ...


def clean_title(title: str) -> str:
    """The title as stored: trimmed, not blank, at most MAX_TITLE characters."""
    title = title.strip()
    if not title:
        raise InvalidNote("a note needs a title")
    if len(title) > MAX_TITLE:
        raise InvalidNote(f"a title is at most {MAX_TITLE} characters")
    return title


def count_words(text: str) -> int:
    """The digest's measure, run by the `note_word_count` task."""
    return len(text.split())


def digest_input(note_id: int, body: str) -> dict[str, object]:
    return {"noteId": note_id, "body": body}
