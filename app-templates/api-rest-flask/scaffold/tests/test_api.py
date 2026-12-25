from flask.testing import FlaskClient

from app.factory import create_app
from tests.fakes import MemoryNotes, RecordingWorkflows


def client(ready: bool = True) -> FlaskClient:
    def ping() -> None:
        if not ready:
            raise ConnectionError("no database")

    return create_app(repository=MemoryNotes(), workflows=RecordingWorkflows(), ping=ping).test_client()


def test_healthz_answers_while_the_process_runs() -> None:
    assert client(ready=False).get("/healthz").get_json() == {"status": "ok"}


def test_readyz_is_a_503_problem_while_the_database_does_not_answer() -> None:
    res = client(ready=False).get("/readyz")
    assert res.status_code == 503
    assert res.mimetype == "application/problem+json"
    assert res.get_json()["status"] == 503


def test_a_note_is_created_listed_and_read() -> None:
    c = client()
    created = c.post("/api/v1/notes", json={"title": "Plan", "body": "one two"})
    assert created.status_code == 201
    note = created.get_json()
    assert created.headers["Location"] == f"/api/v1/notes/{note['id']}"
    assert c.get(f"/api/v1/notes/{note['id']}").get_json() == note
    assert c.get("/api/v1/notes").get_json() == {"items": [note], "limit": 50, "offset": 0}


def test_an_invalid_note_is_a_422_problem_naming_the_field() -> None:
    res = client().post("/api/v1/notes", json={"title": ""})
    assert res.status_code == 422
    assert res.mimetype == "application/problem+json"
    assert res.get_json()["errors"][0]["location"] == ["title"]


def test_a_body_that_is_not_a_json_object_is_a_400_problem() -> None:
    res = client().post("/api/v1/notes", data="nope", content_type="text/plain")
    assert res.status_code == 400
    assert res.mimetype == "application/problem+json"


def test_a_page_over_the_limit_is_a_422_problem() -> None:
    assert client().get("/api/v1/notes?limit=500").status_code == 422


def test_a_missing_note_is_a_404_problem() -> None:
    res = client().get("/api/v1/notes/9")
    assert res.status_code == 404
    assert res.get_json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "no note 9",
        "instance": "/api/v1/notes/9",
    }


def test_an_unknown_route_is_a_404_problem() -> None:
    res = client().get("/nope")
    assert res.status_code == 404
    assert res.mimetype == "application/problem+json"


def test_a_digest_is_accepted_with_its_workflow_id() -> None:
    c = client()
    note = c.post("/api/v1/notes", json={"title": "Plan", "body": "one two"}).get_json()
    res = c.post(f"/api/v1/notes/{note['id']}/digest")
    assert res.status_code == 202
    assert res.get_json() == {"workflow_id": "wf-1"}


def test_a_digest_with_no_conductor_server_is_a_503_problem() -> None:
    from app.workflow.conductor import ConductorClient

    c = create_app(repository=MemoryNotes(), workflows=ConductorClient(""), ping=lambda: None).test_client()
    note = c.post("/api/v1/notes", json={"title": "Plan", "body": "one two"}).get_json()
    res = c.post(f"/api/v1/notes/{note['id']}/digest")
    assert res.status_code == 503
    assert res.mimetype == "application/problem+json"
    assert "CONDUCTOR_SERVER_URL" in res.get_json()["detail"]
