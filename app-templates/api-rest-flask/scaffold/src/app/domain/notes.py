"""Notes: the rules for creating, reading and digesting a note."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

MAX_TITLE = 200
MAX_BODY = 10_000
MAX_PAGE = 100
DIGEST_WORKFLOW = "note_digest"


@dataclass(frozen=True)
class Note:
    id: int
    title: str
    body: str
    created_at: datetime


class NoteNotFound(LookupError):
    def __init__(self, note_id: int) -> None:
        super().__init__(f"no note {note_id}")
        self.note_id = note_id


class InvalidNote(ValueError):
    pass


class WorkflowsUnavailable(RuntimeError):
    """No workflow server is configured (CONDUCTOR_SERVER_URL is empty): the work cannot be started."""


class NoteRepository(Protocol):
    def add(self, title: str, body: str) -> Note: ...

    def get(self, note_id: int) -> Note | None: ...

    def page(self, limit: int, offset: int) -> list[Note]: ...


class WorkflowStarter(Protocol):
    def start(self, name: str, workflow_input: dict[str, object], correlation_id: str | None = None) -> str: ...


def count_words(text: str) -> int:
    """The digest's measure, run by the `note_word_count` task."""
    return len(text.split())


class NoteService:
    def __init__(self, notes: NoteRepository, workflows: WorkflowStarter) -> None:
        self._notes = notes
        self._workflows = workflows

    def create(self, title: str, body: str) -> Note:
        title = title.strip()
        if not title:
            raise InvalidNote("a note needs a title")
        if len(title) > MAX_TITLE:
            raise InvalidNote(f"a title is at most {MAX_TITLE} characters")
        if len(body) > MAX_BODY:
            raise InvalidNote(f"a body is at most {MAX_BODY} characters")
        return self._notes.add(title, body)

    def get(self, note_id: int) -> Note:
        note = self._notes.get(note_id)
        if note is None:
            raise NoteNotFound(note_id)
        return note

    def page(self, limit: int = 50, offset: int = 0) -> list[Note]:
        if not 1 <= limit <= MAX_PAGE:
            raise InvalidNote(f"limit is between 1 and {MAX_PAGE}")
        if offset < 0:
            raise InvalidNote("offset is 0 or more")
        return self._notes.page(limit, offset)

    def start_digest(self, note_id: int) -> str:
        """Starts the note's digest on Conductor and returns the workflow id: the work runs there, not here."""
        note = self.get(note_id)
        return self._workflows.start(DIGEST_WORKFLOW, {"noteId": note.id, "body": note.body}, f"note-{note.id}")
