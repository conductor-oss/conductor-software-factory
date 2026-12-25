import pytest
from django.test import Client


@pytest.mark.django_db
def test_anonymous_requests_cannot_read_or_modify_notes(client: Client) -> None:
    assert client.get("/").status_code == 401
    assert client.post("/", {"title": "Unauthorized"}).status_code == 401
    assert client.get("/", HTTP_ACCEPT="text/html")["Location"] == "/auth/welcome"
    assert b"Continue with single sign-on" in client.get("/auth/welcome").content
    assert client.get("/healthz").status_code == 200
