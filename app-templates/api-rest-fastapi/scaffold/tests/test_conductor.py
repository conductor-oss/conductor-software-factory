import json

import httpx

from app.workflow.conductor import ConductorClient
from app.workflow.worker import note_word_count


def test_starting_a_workflow_posts_its_input_and_returns_the_id() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="abc-123")

    client = ConductorClient("http://conductor/api/", transport=httpx.MockTransport(handler))
    assert client.start("note_digest", {"noteId": 1}, "note-1") == "abc-123"
    assert str(seen[0].url) == "http://conductor/api/workflow"
    assert json.loads(seen[0].content) == {"name": "note_digest", "input": {"noteId": 1}, "correlationId": "note-1"}


def test_the_word_count_task_counts_the_body() -> None:
    assert note_word_count("one two three") == {"words": 3}
