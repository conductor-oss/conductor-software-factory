from fastapi.testclient import TestClient

from app.main import create_app
from tests.fakes import MemoryNotes, RecordingWorkflows


def client(ready: bool = True) -> TestClient:
    def ping() -> None:
        if not ready:
            raise ConnectionError("no database")

    return TestClient(create_app(repository=MemoryNotes(), workflows=RecordingWorkflows(), ping=ping))


def test_healthz_answers_while_the_process_runs() -> None:
    assert client(ready=False).get("/healthz").json() == {"status": "ok"}


def test_readyz_is_a_503_problem_while_the_database_does_not_answer() -> None:
    res = client(ready=False).get("/readyz")
    assert res.status_code == 503
    assert res.headers["content-type"] == "application/problem+json"
    assert res.json()["status"] == 503


def test_a_note_is_created_listed_and_read() -> None:
    c = client()
    created = c.post("/api/v1/notes", json={"title": "Plan", "body": "one two"})
    assert created.status_code == 201
    note = created.json()
    assert created.headers["location"] == f"/api/v1/notes/{note['id']}"
    assert c.get(f"/api/v1/notes/{note['id']}").json() == note
    assert c.get("/api/v1/notes").json() == {"items": [note], "limit": 50, "offset": 0}


def test_an_invalid_note_is_a_422_problem_naming_the_field() -> None:
    res = client().post("/api/v1/notes", json={"title": ""})
    assert res.status_code == 422
    assert res.headers["content-type"] == "application/problem+json"
    assert res.json()["errors"][0]["location"] == ["body", "title"]


def test_a_missing_note_is_a_404_problem() -> None:
    res = client().get("/api/v1/notes/9")
    assert res.status_code == 404
    assert res.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "no note 9",
        "instance": "/api/v1/notes/9",
    }


def test_a_digest_is_accepted_with_its_workflow_id() -> None:
    c = client()
    note = c.post("/api/v1/notes", json={"title": "Plan", "body": "one two"}).json()
    res = c.post(f"/api/v1/notes/{note['id']}/digest")
    assert res.status_code == 202
    assert res.json() == {"workflow_id": "wf-1"}


def test_a_digest_with_no_conductor_server_is_a_503_problem() -> None:
    from app.workflow.conductor import ConductorClient

    c = TestClient(create_app(repository=MemoryNotes(), workflows=ConductorClient(""), ping=lambda: None))
    note = c.post("/api/v1/notes", json={"title": "Plan", "body": "one two"}).json()
    res = c.post(f"/api/v1/notes/{note['id']}/digest")
    assert res.status_code == 503
    assert res.headers["content-type"] == "application/problem+json"
    assert "CONDUCTOR_SERVER_URL" in res.json()["detail"]
