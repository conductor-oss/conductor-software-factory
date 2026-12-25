"""In-memory stand-ins for the repository and Conductor: the domain and HTTP tests need no database or network."""

from datetime import UTC, datetime

from app.domain.notes import Note


class MemoryNotes:
    def __init__(self) -> None:
        self.notes: dict[int, Note] = {}

    def add(self, title: str, body: str) -> Note:
        note = Note(id=len(self.notes) + 1, title=title, body=body, created_at=datetime.now(UTC))
        self.notes[note.id] = note
        return note

    def get(self, note_id: int) -> Note | None:
        return self.notes.get(note_id)

    def page(self, limit: int, offset: int) -> list[Note]:
        newest = sorted(self.notes.values(), key=lambda n: (n.created_at, n.id), reverse=True)
        return newest[offset : offset + limit]


class RecordingWorkflows:
    def __init__(self) -> None:
        self.started: list[tuple[str, dict[str, object], str | None]] = []

    def start(self, name: str, workflow_input: dict[str, object], correlation_id: str | None = None) -> str:
        self.started.append((name, workflow_input, correlation_id))
        return f"wf-{len(self.started)}"
