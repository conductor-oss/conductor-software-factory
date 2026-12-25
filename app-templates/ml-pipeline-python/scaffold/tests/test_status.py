import json
import threading
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer

import pytest

from mlpipeline import flow, status
from mlpipeline.config import PipelineConfig, Settings
from tests.conftest import ROOT


@pytest.fixture
def page(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.chdir(ROOT)
    server = ThreadingHTTPServer(("127.0.0.1", 0), status.handler_for(settings))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def get(url: str) -> dict[str, object]:
    with urllib.request.urlopen(url) as res:  # noqa: S310 - a local test server
        body: dict[str, object] = json.load(res)
        return body


def test_the_status_page_answers_before_any_run(page: str) -> None:
    assert get(f"{page}/healthz") == {"status": "ok"}
    body = get(f"{page}/")
    assert body["champion"] is None and body["predictions"] == []


def test_the_status_page_shows_the_champion_and_its_predictions(
    page: str, settings: Settings, cfg: PipelineConfig
) -> None:
    flow.run_all(settings, cfg, "2026-01-15", "run-1")
    body = get(f"{page}/")
    champion = body["champion"]
    assert isinstance(champion, dict) and champion["version"] == "1"
    assert body["predictions"] == ["2026-01-15"]
    assert body["modelCards"] == ["churn-classifier-v1.md"]
