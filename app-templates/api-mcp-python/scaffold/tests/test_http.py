"""The server over streamable HTTP, as ./start.sh, the image and Conductor's MCP tasks reach it."""

from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from app.server import mcp

ACCEPT = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    # One app for the module: the SDK's session manager runs once per server instance. The host is the one the
    # server's DNS-rebinding protection accepts (a local client's), as a real client on 127.0.0.1 sends.
    with TestClient(mcp.streamable_http_app(), base_url="http://127.0.0.1:18130") as c:
        yield c


def test_healthz_answers_while_the_process_runs(client):
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_an_http_client_with_no_session_lists_the_tools(client):
    res = client.post("/mcp", headers=ACCEPT, json=LIST)
    assert res.status_code == 200
    assert "word_count" in res.text
