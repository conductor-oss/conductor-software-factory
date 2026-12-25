import pytest


class RecordingWorkflows:
    """Stands in for Conductor: records each workflow started."""

    def __init__(self) -> None:
        self.started: list[tuple[str, dict[str, object], str | None]] = []

    def start(self, name: str, workflow_input: dict[str, object], correlation_id: str | None = None) -> str:
        self.started.append((name, workflow_input, correlation_id))
        return f"wf-{len(self.started)}"


@pytest.fixture
def workflows(monkeypatch: pytest.MonkeyPatch) -> RecordingWorkflows:
    recording = RecordingWorkflows()
    monkeypatch.setattr("notes.views.workflows", lambda: recording)
    return recording
