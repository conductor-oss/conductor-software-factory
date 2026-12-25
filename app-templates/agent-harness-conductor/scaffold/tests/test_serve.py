import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from harness import serve


def get(server, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}{path}") as res:
        return res.status, json.loads(res.read())


def test_the_harness_answers_its_health_with_no_conductor_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), serve.handler_for({"conductor": "", "workers": None}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert get(server, "/healthz") == (200, {"status": "ok"})
        code, body = get(server, "/")
        assert code == 200
        assert body["conductor"] is None and body["workersRunning"] is False
        assert "CONDUCTOR_SERVER_URL is not set" in body["note"]
    finally:
        server.shutdown()
        server.server_close()


def test_the_status_names_every_worker_workflow_and_tool():
    body = serve.status("http://conductor.example/api", True)
    assert body["workflows"] == ["agent_harness"]
    assert body["workers"] == ["evaluate_rules", "get_time", "harness_observe", "harness_prepare", "harness_step"]
    assert {"get_time", "evaluate_rules"} <= set(body["tools"])
    assert body["note"] == ""
