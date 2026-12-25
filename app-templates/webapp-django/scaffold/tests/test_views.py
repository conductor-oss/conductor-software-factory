"""The pages, on SQLite and (under scripts/with-postgres.sh) PostgreSQL (pytest-django)."""

import pytest
from django.contrib.auth.models import User
from django.test import Client

from notes.models import Note
from tests.conftest import RecordingWorkflows
from workflow.conductor import ConductorClient

pytestmark = pytest.mark.django_db


def test_the_list_page_shows_the_empty_state_and_the_form(client: Client) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert b"No notes yet" in page.content
    assert b'name="csrfmiddlewaretoken"' in page.content


def test_a_note_is_created_and_shown_on_its_page(client: Client) -> None:
    res = client.post("/", {"title": "  Plan ", "body": "one two"})
    note = Note.objects.get()
    assert note.title == "Plan"
    assert res.status_code == 302 and res["Location"] == f"/notes/{note.pk}/"
    page = client.get(res["Location"])
    assert b"Plan" in page.content and b"one two" in page.content


def test_a_blank_title_is_shown_as_a_field_error_and_nothing_is_saved(client: Client) -> None:
    res = client.post("/", {"title": "   ", "body": ""})
    assert res.status_code == 422
    assert b"ui-field__error" in res.content
    assert not Note.objects.exists()


def test_a_post_without_its_csrf_token_is_refused() -> None:
    res = Client(enforce_csrf_checks=True).post("/", {"title": "Plan"})
    assert res.status_code == 403


def test_a_missing_note_is_a_404() -> None:
    assert Client().get("/notes/999/").status_code == 404


def test_starting_a_digest_starts_the_note_digest_workflow(client: Client, workflows: RecordingWorkflows) -> None:
    note = Note.objects.create(title="Plan", body="one two three")
    res = client.post(f"/notes/{note.pk}/digest", follow=True)
    assert workflows.started == [("note_digest", {"noteId": note.pk, "body": "one two three"}, f"note-{note.pk}")]
    assert b"wf-1" in res.content


def test_the_digest_is_started_only_by_a_post(client: Client, workflows: RecordingWorkflows) -> None:
    note = Note.objects.create(title="Plan")
    assert client.get(f"/notes/{note.pk}/digest").status_code == 405
    assert workflows.started == []


def test_notes_are_in_the_admin(admin_client: Client, admin_user: User) -> None:
    Note.objects.create(title="Plan")
    assert b"Plan" in admin_client.get("/admin/notes/note/").content


def test_a_digest_with_no_conductor_server_says_so_with_a_503(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("notes.views.workflows", lambda: ConductorClient(""))
    note = Note.objects.create(title="Plan", body="one two")
    res = client.post(f"/notes/{note.pk}/digest")
    assert res.status_code == 503
    assert b"CONDUCTOR_SERVER_URL" in res.content
