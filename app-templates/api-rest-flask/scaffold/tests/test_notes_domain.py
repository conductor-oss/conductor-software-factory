import pytest

from app.domain.notes import InvalidNote, NoteNotFound, NoteService, count_words
from tests.fakes import MemoryNotes, RecordingWorkflows


def service() -> tuple[NoteService, RecordingWorkflows]:
    workflows = RecordingWorkflows()
    return NoteService(MemoryNotes(), workflows), workflows


def test_a_note_is_created_with_its_title_trimmed() -> None:
    notes, _ = service()
    note = notes.create("  Groceries  ", "milk, eggs")
    assert note.title == "Groceries"
    assert notes.get(note.id) == note


def test_a_blank_title_is_refused() -> None:
    notes, _ = service()
    with pytest.raises(InvalidNote, match="needs a title"):
        notes.create("   ", "")


def test_a_missing_note_is_not_found() -> None:
    notes, _ = service()
    with pytest.raises(NoteNotFound):
        notes.get(42)


def test_a_page_larger_than_the_limit_is_refused() -> None:
    notes, _ = service()
    with pytest.raises(InvalidNote):
        notes.page(limit=101)


def test_a_digest_starts_the_note_digest_workflow_with_the_note() -> None:
    notes, workflows = service()
    note = notes.create("Plan", "one two three")
    assert notes.start_digest(note.id) == "wf-1"
    assert workflows.started == [("note_digest", {"noteId": note.id, "body": "one two three"}, f"note-{note.id}")]


def test_words_are_counted_on_whitespace() -> None:
    assert count_words("  one two\nthree\tfour ") == 4
    assert count_words("") == 0
