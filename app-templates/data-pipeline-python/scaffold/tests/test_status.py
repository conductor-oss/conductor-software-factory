import json
import threading
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer

import pytest

from pipeline import flow, status
from pipeline.config import Settings
from tests.conftest import RUN_DATE


@pytest.fixture
def page(settings: Settings) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), status.handler_for(settings.data_dir))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def get(url: str) -> dict[str, object]:
    with urllib.request.urlopen(url) as res:  # noqa: S310 - a local test server
        body: dict[str, object] = json.load(res)
        return body


def test_the_status_page_answers_with_no_run_yet(page: str) -> None:
    assert get(f"{page}/healthz") == {"status": "ok"}
    assert get(f"{page}/") == {"pipeline": "daily_orders", "runs": []}


def test_the_status_page_shows_the_latest_run_of_each_date(page: str, settings: Settings) -> None:
    flow.run_all(settings, RUN_DATE, "run-1")
    runs = get(f"{page}/")["runs"]
    assert isinstance(runs, list) and [(r["runId"], r["runDate"]) for r in runs] == [("run-1", RUN_DATE)]


def test_the_bundled_sample_runs_within_the_default_reject_ratio(settings: Settings) -> None:
    sample = Settings.from_env({"DATA_DIR": str(settings.data_dir)})
    result = flow.run_all(sample, RUN_DATE, "sample-1")
    assert result["rows"] > 0
