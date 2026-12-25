import json
from http.server import ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import httpx
import pytest

from console import app, a2a_agents as a2a


def test_the_native_dispatcher_and_agent_cards_cover_exactly_the_factory_agents():
    from pathlib import Path
    folder = Path(__file__).resolve().parents[2] / "workers/workflows"
    defs = [json.loads(path.read_text()) for path in folder.glob("*.json")]
    exposed = {d["name"] for d in defs if d.get("metadata", {}).get("a2a.enabled")}
    assert exposed == {*a2a.AGENTS.values(), a2a.START_AGENT}
    assert all(d["metadata"]["a2a.tags"] for d in defs if d["name"] in exposed)
    dispatch = next(d for d in defs if d["name"] == a2a.START_AGENT)
    validate, = dispatch["tasks"]
    launch, = validate["decisionCases"]["allowed"]
    assert set(validate["inputParameters"]["allowed"]) == set(a2a.AGENTS.values())
    assert validate["defaultCase"][0]["inputParameters"]["terminationStatus"] == "FAILED"
    assert launch["type"] == "START_WORKFLOW"


def test_native_submission_forwards_the_entire_launch_payload_and_selected_domain():
    settings = {"modelProfile": "custom", "modelPolicy": {"roles": {}}, "modelPolicySource": "snapshot",
                "modelPolicySha256": "hash", "modelsConfig": {"plan": "m"}, "modelOverrides": {"review": "r"},
                "description": "Check this change"}
    domains = {"*": "private-worker"}
    run = str(uuid4())
    def call(method, path, body=None):
        if "/correlated/" in path:
            return 200, []
        assert path == a2a.NATIVE + a2a.START_AGENT and body["method"] == "message/send"
        assert body["params"]["message"]["parts"][0]["data"] == {"agent": "qa", "settings": settings, "domains": domains}
        return 200, {"result": {"id": str(uuid4()), "status": {"state": "completed"},
                                "artifacts": [{"parts": [{"kind": "data", "data": {"run": run}}]}]}}
    start = {"name": "qa", "input": settings, "taskToDomain": domains}
    assert a2a.start_once(start, "owner", {"a2aMessageId": "one"}, call) == (200, run)


def test_a_retry_recovers_an_accepted_dispatch_after_the_connection_was_lost():
    dispatch, run = str(uuid4()), str(uuid4())
    def call(method, path, body=None):
        if path.startswith("/workflow/qa/correlated/"):
            return 200, []
        if path.startswith("/workflow/factory_a2a_start/correlated/"):
            return 200, [{"correlationId": path.split("/")[-1].split("?")[0], "workflowId": dispatch}]
        assert method == "POST" and path == a2a.NATIVE + a2a.START_AGENT
        assert body["method"] == "tasks/get" and body["params"]["id"] == dispatch
        return 200, {"result": {"id": dispatch, "status": {"state": "completed"},
                                "artifacts": [{"parts": [{"kind": "data", "data": {"run": run}}]}]}}
    assert a2a.start_once({"name": "qa", "input": {}}, "owner", {"a2aMessageId": "same"}, call) == (200, run)


def test_missing_native_a2a_returns_unavailable_without_starting_a_workflow():
    def unavailable(method, path, body=None):
        if "/correlated/" in path:
            return 200, []
        assert path.startswith(a2a.NATIVE)
        return 404, {}
    status, _ = a2a.discover("https://factory.example", "/a2a/build" + a2a.CARD, unavailable)
    assert status == 503
    status, _ = a2a.start_once({"name": "swarm", "input": {}}, "owner", {"a2aMessageId": "one"}, unavailable)
    assert status == 503


@pytest.fixture
def client():
    from console.identity import LocalOperator
    login = LocalOperator()
    author = login.actor["author"]
    with ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(identity=login)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}") as http:
                headers = {"Origin": str(http.base_url).rstrip("/")}
                assert http.post("/api/me/a2a-token").status_code == 403
                credential = http.post("/api/me/a2a-token", headers=headers).json()["token"]
                yield http, {"Authorization": "Bearer " + credential}, headers, author
        finally:
            server.shutdown()


@pytest.mark.parametrize("credential", ["session", "api-key"])
@pytest.mark.parametrize("name", list(a2a.AGENTS))
def test_each_agent_starts_the_registered_workflow_and_returns_its_owned_task(client, name, credential, monkeypatch, tmp_path):
    http, auth, browser, author = client
    if credential == "api-key":
        issued = http.post("/api/me/a2a-keys", headers=browser, json={"name": "pipeline"})
        assert issued.status_code == 201
        auth = {"Authorization": "Bearer " + issued.json()["key"]}
    run = str(uuid4())
    starts = []

    def conductor(method, path, body=None, **kwargs):
        if path.endswith(a2a.CARD):
            assert path == a2a.NATIVE + a2a.AGENTS[name] + a2a.CARD
            return 200, {"protocolVersion": "0.3.0", "skills": [{"id": a2a.AGENTS[name]}]}
        if "/correlated/" in path:
            return 200, [{"correlationId": starts[0]["key"], "workflowId": run}] if starts else []
        if path == a2a.NATIVE + a2a.START_AGENT:
            msg = body["params"]["message"]
            assert body["method"] == "message/send" and msg["messageId"] == msg["contextId"]
            starts.append({**msg["parts"][0]["data"], "key": msg["contextId"]})
            return 200, {"result": {"id": str(uuid4()), "status": {"state": "completed"},
                                    "artifacts": [{"parts": [{"kind": "data", "data": {"run": run}}]}]}}
        if method == "POST":
            assert path == a2a.NATIVE + a2a.AGENTS[name] and body["method"] == "tasks/get"
            return 200, {"result": {"id": run, "kind": "task", "status": {"state": "completed"},
                                    "artifacts": [{"parts": [{"kind": "data", "data": {"summary": "done",
                                    "tokenUsed": "private", **({"delivered": False} if name == "qa" else {})}}]}]}}
        assert path == f"/workflow/{run}?includeTasks=false"
        return 200, {"workflowType": starts[0]["agent"], "status": "COMPLETED", "input": starts[0]["settings"]}

    monkeypatch.setattr(app, "_conductor", conductor)
    index = http.get("/a2a").json()
    assert set(index) == set(a2a.AGENTS)
    card = http.get(f"/a2a/{name}" + a2a.CARD).json()
    assert card["url"] + a2a.CARD == index[name] and card["skills"][0]["id"] == name
    fields = {"repoPath": str(tmp_path)}
    if name == "review":
        fields = {"link": "https://github.com/example/project/pull/5"}
    if name == "deploy":
        fields.update(gcpProject="example", gcpRegion="us-central1")
    parts = [{"kind": "data", "data": fields}]
    if name != "deploy":
        parts.append({"kind": "text", "text": "Check this project"})
    msg = {"kind": "message", "role": "user", "messageId": "one", "contextId": "conversation", "parts": parts}

    def rpc(method, params, endpoint=name):
        return http.post("/a2a/" + endpoint, headers=auth,
                         json={"jsonrpc": "2.0", "id": 3, "method": method, "params": params}).json()

    response = rpc("message/send", {"message": msg})
    assert "result" in response, response
    task = response["result"]
    assert rpc("message/send", {"message": msg})["result"] == task and len(starts) == 1
    assert task["id"] == run and task["contextId"] == "conversation"
    assert task["status"]["state"] == "completed" and "private" not in json.dumps(task)
    assert rpc("tasks/get", {"id": run})["result"] == task
    assert starts[0]["agent"] == a2a.AGENTS[name] and starts[0]["domains"] == {}
    assert app.actors.launch_record(run)["author"] == author
    if name == "review":
        assert starts[0]["settings"]["approve"] and starts[0]["settings"]["reviewGuidance"] == "Check this project"
    assert rpc("tasks/cancel", {"id": run})["error"]["code"] == -32002
    other = "qa" if name != "qa" else "build"
    assert rpc("tasks/cancel", {"id": run}, other)["error"]["code"] == -32001
    monkeypatch.setattr(app.actors, "can_change", lambda *_: False)
    assert rpc("tasks/get", {"id": run})["error"]["code"] == -32001
    assert rpc("tasks/cancel", {"id": run})["error"]["code"] == -32001


@pytest.mark.parametrize("backend", ["files", "postgres"])
def test_concurrent_retries_start_once_even_when_conductor_ignores_idempotency_keys(backend, monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    if backend == "postgres":
        dsn = os.environ.get("SWARM_TEST_PG_DSN")
        if not dsn:
            pytest.skip("requires the scratch Postgres database")
        monkeypatch.setenv("FACTORY_STORAGE", backend)
        monkeypatch.setenv("FACTORY_PG_DSN", dsn)
    runs = []
    together = Barrier(2)

    def call(method, path, body=None):
        if method == "GET":
            return 200, runs[:]
        run = str(uuid4())
        runs.append({"workflowId": run, "correlationId": body["params"]["message"]["contextId"]})
        return 200, {"result": {"id": str(uuid4()), "status": {"state": "completed"},
                                "artifacts": [{"parts": [{"kind": "data", "data": {"run": run}}]}]}}

    def submit():
        together.wait()
        return a2a.start_once({"name": "qa", "input": {}}, "caller", {"a2aMessageId": "one"}, call)

    with ThreadPoolExecutor(2) as threads:
        a, b = threads.submit(submit), threads.submit(submit)
        assert a.result() == b.result()
    assert len(runs) == 1


def test_cancel_uses_native_a2a_and_starts_the_termination_retrospective(client, monkeypatch):
    http, auth, _, author = client
    run = str(uuid4())
    wf = {"workflowType": "chore", "status": "RUNNING"}
    app._record_start(run, author)
    calls = []
    def conductor(method, path, body=None):
        if method == "GET":
            return 200, wf
        calls.append((path, body))
        if path == a2a.NATIVE + "chore":
            assert body["method"] == "tasks/cancel" and body["params"]["id"] == run
            return 200, {"result": {"kind": "task", "id": run, "status": {"state": "canceled"}}}
        assert path == "/workflow" and body["name"] == "run_retrospective"
        return 200, str(uuid4())

    monkeypatch.setattr(app, "_conductor", conductor)
    request = {"jsonrpc": "2.0", "id": 1, "method": "tasks/cancel", "params": {"id": run}}
    assert http.post("/a2a/chores", headers=auth, json=request).json()["result"]["status"]["state"] == "canceled"
    assert len(calls) == 2


def test_key_expiry_is_enforced_for_every_agent_and_invalid_lifetimes_do_not_issue_keys(client):
    http, _, browser, _ = client
    from console.identity import LocalOperator
    login = LocalOperator()
    route = "/api/me/a2a-keys"
    for ttl in (False, 0, -1, 1.5, "30", 2**31):
        assert http.post(route, headers=browser, json={"name": "invalid", "ttlSeconds": ttl}).status_code == 400
    assert all(row["name"] != "invalid" for row in http.get(route, headers=browser).json()["keys"])
    key = http.post(route, headers=browser, json={"name": "CI", "ttlSeconds": 3600}).json()
    assert key["expires"] == key["created"] + 3600
    assert key["expires"] in {row["expires"] for row in http.get(route, headers=browser).json()["keys"]}
    auth = {"Authorization": "Bearer " + key["key"]}
    assert http.post("/a2a/qa", headers=auth, json={}).status_code == 200
    login.query("UPDATE a2a_api_keys SET expires=unixepoch() WHERE id=?", key["id"])
    for agent in a2a.AGENTS:
        assert http.post("/a2a/" + agent, headers=auth, json={}).status_code == 401


@pytest.mark.parametrize("name", list(a2a.AGENTS))
def test_card_examples_use_plain_text_and_satisfy_the_advertised_schemas(name):
    from jsonschema import Draft202012Validator
    from console import a2a_inputs
    status, card = a2a.discover("https://factory.example", "/a2a/" + name + a2a.CARD,
                                lambda *_: (200, {"protocolVersion": "0.3.0", "skills": [{}]}))
    assert status == 200 and "text/plain" in card["skills"][0]["inputModes"]
    extensions = {entry["uri"]: entry for entry in card["capabilities"]["extensions"]}
    assert a2a.turn_history.URI in extensions
    extension = extensions[a2a_inputs.EXTENSION]
    assert extension["uri"] == a2a_inputs.EXTENSION
    contract = extension["params"]
    example = contract["messageSendParams"]
    assert contract["conductorInput"]["text"] == example["message"]["parts"][0]["text"]
    request = a2a._launch_request(name, example)
    assert request["values"][a2a_inputs.brief_field(a2a.AGENTS[name])]
    for schema, obj in [(contract["messageSchema"], example["message"]), (contract["inputSchema"], request["values"])]:
        Draft202012Validator.check_schema(schema)
        v = Draft202012Validator(schema)
        v.validate(obj)
        assert not v.is_valid({})
    if name == "deploy":
        assert request["values"]["gcpRegion"] == "us-central1"
    if name == "chores":
        assert request["values"] == {"repoPath": "/work/shop", "description": "run `git ls-files`"}
        assert not v.is_valid({"repoPath": "/work/shop", "tool": "run-an-exact-command"})


def test_an_ambiguous_text_target_requests_clarification_and_explicit_fields_disambiguate():
    from console import a2a_inputs
    text = "Compare https://github.com/example/one and https://github.com/example/two."
    with pytest.raises(ValueError, match="one target"):
        a2a_inputs.apply_text("chore", text, {})
    values = {"repoPath": "/work/shop"}
    a2a_inputs.apply_text("chore", text, values)
    assert values == {"repoPath": "/work/shop", "description": text}


def test_live_progress_follows_active_children_and_only_publishes_tool_names():
    run, child, closed = (str(uuid4()) for _ in range(3))
    executions = {
        run: {"tasks": [{"taskType": "SUB_WORKFLOW", "status": "COMPLETED", "subWorkflowId": closed},
                        {"taskType": "SUB_WORKFLOW", "status": "IN_PROGRESS", "subWorkflowId": child}]},
        child: {"tasks": [{"taskType": "coding_agent", "status": "SCHEDULED", "startTime": 1,
                           "inputData": {"templateKey": "swarm_rule"},
                           "outputData": {"numTurns": 7, "toolCalls": 3, "turns": [
                               {"tools": ["Read private-path", "Bash"], "commands": ["private-command"],
                                "text": "private-text"}]}}]}}
    def lookup(method, path):
        return 200, executions[path.split("/")[2].split("?")[0]]

    task = {"id": run, "kind": "task", "status": {"state": "working"}}
    def message():
        return a2a._present("build", task, {}, "http://console", lookup)["status"]["message"]
    first = message()
    assert first == message()
    text = first["parts"][0]["text"]
    assert "architect" in text and "Read, Bash" in text and "3 tool calls" in text
    assert "private" not in json.dumps(first)
    executions[child]["tasks"][0]["outputData"]["numTurns"] = 8
    assert first["messageId"] != message()["messageId"]


def test_missing_activity_does_not_fail_the_agent_poll():
    task = {"id": str(uuid4()), "kind": "task", "status": {"state": "working"}}
    def unavailable(*args):
        raise OSError("backend unavailable")
    result = a2a._present("chores", task, {}, "", unavailable)
    assert result["status"]["state"] == "working"
    assert result["status"]["message"]["parts"] == [{"kind": "text", "text": "Factory run in progress"}]
