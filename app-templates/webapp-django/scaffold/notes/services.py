"""The service layer: what the views ask of notes. Views hold no queries and no rules; this module holds no HTTP."""

from django.db.models import QuerySet

from notes.domain import DIGEST_WORKFLOW, WorkflowStarter, clean_title, digest_input
from notes.models import Note

PAGE = 50


def create_note(title: str, body: str) -> Note:
    return Note.objects.create(title=clean_title(title), body=body)


def recent_notes(limit: int = PAGE) -> QuerySet[Note]:
    return Note.objects.order_by("-created_at", "-id")[:limit]


def get_note(note_id: int) -> Note:
    """Raises Note.DoesNotExist for an unknown id."""
    return Note.objects.get(pk=note_id)


def start_digest(note: Note, workflows: WorkflowStarter) -> str:
    """Starts the note's digest on Conductor and returns the workflow id: the work runs there, not in the request."""
    return workflows.start(DIGEST_WORKFLOW, digest_input(note.pk, note.body), f"note-{note.pk}")
