"""Phase 3 web Swarm Console: a view + editor over the boards (§4.8), stdlib only.

Exercises the pure request logic (handle_get/handle_post) and the steering writes without a socket:
the console reads the same fold the Lead/monitor use and its POST steer is an authored board write.
"""
import ast
import pytest
import os
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "console"))
sys.path.insert(0, str(ROOT / "workers"))

import app as console  # noqa: E402

AUTH = {"Authorization": "Bearer test-token"}
from common import team_board as tb  # noqa: E402


def _seed(monkeypatch, tmp_path):
    bb = str(tmp_path / "bb")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", bb)
    cid = "run-con"
    tb.post_item(cid, "lead", {"id": "email", "title": "Email channel", "files": ["registry.py"]})
    tb.set_state(cid, "lead", "email", tb.IN_PROGRESS)
    tb.post_lesson(cid, "x", "registry is append-only", confidence="high")
    from common import blackboard
    blackboard.post_fact(cid, 'human:ops@example.com', 'launched', {})
    blackboard.post_fact(cid, "monitor", tb.EXCEPTION_KIND, {"item": "dead", "kind": "blocked", "detail": "terminal failure needs a human",
                                                         "severity": "high", "by": "monitor", "resolved": False})
    return bb, cid


def test_runs_and_board_and_page(monkeypatch, tmp_path):
    bb, cid = _seed(monkeypatch, tmp_path)
    status, ctype, body = console.handle_get("/api/runs", {}, bb)
    assert status == 200 and cid in json.loads(body)["runs"]

    status, ctype, body = console.handle_get("/api/board", {"run": [cid], "ceiling": ["10"]}, bb)
    v = json.loads(body)
    assert status == 200 and v["rollup"]["total"] == 1
    assert len(v["exceptions"]) == 1 and v["exceptions"][0]["kind"] == "blocked"
    assert v["burn"]["ceilingUsd"] == 10.0

    status, ctype, body = console.handle_get("/", {}, bb)
    assert status == 200 and b"Conductor Software Factory" in body and ctype.startswith("text/html")

    assert console.handle_get("/nope", {}, bb)[0] == 404
    assert console.handle_get("/api/board", {}, bb)[0] == 400  # run required


def test_a_saved_note_shows_the_senders_email_in_each_console_view(monkeypatch, tmp_path):
    import board_trace
    import swarm_state
    from common import actors

    bb, run = _seed(monkeypatch, tmp_path)
    author = "human:profile-example@factory.invalid"
    actors.remember_display(author, {"name": "Alice", "email": "alice@example.com"})
    tb.post_directive(run, author, "email", "use alpine")
    expected = "directive [advisory] from alice@example.com: use alpine"
    note = next(e for e in swarm_state._recent([run]) if e["kind"] == "directive")
    assert note["summary"] == expected and note["by"] == author
    assert note["publicSummary"] == "A new directive was posted."
    assert expected in [e["summary"] for e in board_trace.item_timeline(run, "email")]
    posts = json.loads(console.handle_get("/api/discussion", {"run": [run]}, bb)[2])["posts"]
    assert next(p["byLabel"] for p in posts if p["by"] == author) == "alice@example.com"
    constraint = console.board_json(run, blackboard_dir=bb)["constraints"][0]
    assert constraint["byLabel"] == "alice@example.com" and constraint["by"] == author


def test_steer_nudge_is_a_board_write_and_approvals_do_not_exist(monkeypatch, tmp_path):
    bb, cid = _seed(monkeypatch, tmp_path)
    # Nudge the email item from the console.
    s, _, b = console.handle_post("/api/steer",
                                  json.dumps({"run": cid, "action": "nudge", "item": "email",
                                              "text": "prefer stdlib"}).encode(), bb, headers=AUTH)
    assert s == 200 and json.loads(b)["ok"] is True
    board = tb.fold_board(cid)
    # Authored as the registered actor resolved from the token — never a caller-supplied name (H16).
    assert any(d["target"] == "email" and d["by"] == "human:ops@example.com" for d in board["directives"])

    # Humans are passive observers: approval actions do not exist (the team decides).
    for action in ("resolve", "accept", "approve_contract", "reject_contract", "release"):
        s, _, _ = console.handle_post("/api/steer", json.dumps(
            {"run": cid, "action": action, "item": "dead", "kind": "blocked"}).encode(), bb, headers=AUTH)
        assert s == 400, action

    # Unknown action / bad json are rejected, not applied.
    assert console.handle_post("/api/steer", json.dumps({'run':cid,'action':'frobnicate'}).encode(), bb, headers=AUTH)[0] == 400
    assert console.handle_post("/api/steer", b'not json', bb, headers=AUTH)[0] == 400
    assert console.handle_post("/other", b'{}', bb, headers=AUTH)[0] == 404


def test_main_entrypoint_is_last_so_page_is_defined_before_serve_blocks():
    """Regression: the ``if __name__ == '__main__': _main()`` guard calls ``serve_forever()``,
    which blocks. If it sits above any module global ``handle_get`` needs (e.g. ``PAGE``), then
    under ``python -m console.app`` execution blocks before that global is bound and ``GET /``
    raises ``NameError: name 'PAGE' is not defined`` at request time — while ``import app``
    (which runs the whole file) hides it. So the blocking entrypoint must be the LAST top-level
    statement, after ``PAGE``. ``handle_get('/')`` returning 200 on an imported module does NOT
    prove this; module execution order does.
    """
    src = (Path(console.__file__)).read_text()
    tree = ast.parse(src)
    main_guard_line = None
    page_assign_line = None
    for node in tree.body:  # top-level statements only
        if (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Name) and node.test.left.id == "__name__"):
            main_guard_line = node.lineno
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "PAGE" for t in node.targets):
            page_assign_line = node.lineno
    assert page_assign_line is not None, "PAGE must be a module-level global"
    assert main_guard_line is not None, "module must have an `if __name__ == '__main__'` guard"
    assert page_assign_line < main_guard_line, (
        "PAGE is defined after the blocking __main__ guard; under `python -m console.app` "
        "serve_forever() blocks before PAGE binds and GET / raises NameError")
    assert main_guard_line == tree.body[-1].lineno, (
        "the blocking __main__ entrypoint must be the last top-level statement")


def test_terminate_ends_the_run_and_starts_its_retrospective():
    """The human's hard stop: terminate the run, and with it every agent session, then start its retrospective
    with the run's own model policy (Conductor never runs a failure workflow for an API termination)."""
    calls = []

    class _Resp:
        def __init__(self, body=b""):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.body

    def opener(req):
        calls.append((req.get_method(), req.full_url, req.data))
        if req.get_method() == "GET":
            return _Resp(json.dumps({"input": {"repoPath": "/repo", "modelProfile": "openai-standard"},
                                     "taskToDomain": {"*": "laptop"}}).encode())
        return _Resp(b"retro-1" if req.get_method() == "POST" else b"")

    from board import terminate_run
    out = terminate_run("run-1", "wrong direction", author="human:ops@example.com", server_url="http://c/api",
                        opener=opener)
    assert out == {"terminated": True, "run": "run-1", "reason": "terminated by human:ops@example.com: wrong direction",
                   "retrospective": "retro-1"}
    assert [c[0] for c in calls] == ["GET", "DELETE", "POST"]
    assert calls[1][1].startswith("http://c/api/workflow/run-1?reason=") and "wrong%20direction" in calls[1][1]
    # POST /workflow (which carries a domain), on the stopped run's own worker when domains are on.
    assert calls[2][1] == "http://c/api/workflow"
    assert json.loads(calls[2][2]) == {"name": "run_retrospective", "input": {
        "runId": "run-1", "verdict": "TERMINATED", "modelProfile": "openai-standard",
        "report": "terminated by human:ops@example.com: wrong direction"}}  # shared mode in this test: no domain


def test_steering_requires_a_registered_actor_and_supports_lifecycle(monkeypatch, tmp_path):
    bb, cid = _seed(monkeypatch, tmp_path)
    body = json.dumps({"run": cid, "action": "nudge", "item": "email", "text": "x"}).encode()
    assert console.handle_post("/api/steer", body, bb)[0] == 401
    assert console.handle_post("/api/steer", body, bb, headers={"Authorization": "Bearer nope"})[0] == 401
    s, _, b = console.handle_post("/api/steer", json.dumps(
        {"run": cid, "action": "nudge", "item": "email", "text": "do not use library X"}).encode(), bb, headers=AUTH)
    assert s == 200 and json.loads(b)["author"] == "human:ops@example.com"
    view = json.loads(console.handle_get("/api/board", {"run": [cid]}, bb)[2])
    con = [c for c in view["constraints"] if c["text"] == "do not use library X"][0]
    assert con["authority"] == "human" and con["id"]
    s, _, _ = console.handle_post("/api/steer", json.dumps(
        {"run": cid, "action": "replace", "item": "email", "directive": con["id"],
         "text": "library X is fine for parsing only"}).encode(), bb, headers=AUTH)
    view = json.loads(console.handle_get("/api/board", {"run": [cid]}, bb)[2])
    texts = [c["text"] for c in view["constraints"]]
    assert "do not use library X" not in texts and "library X is fine for parsing only" in texts
    new = [c for c in view["constraints"] if c["text"].startswith("library X")][0]
    console.handle_post("/api/steer", json.dumps({"run": cid, "action": "lift", "directive": new["id"]}).encode(),
                        bb, headers=AUTH)
    view = json.loads(console.handle_get("/api/board", {"run": [cid]}, bb)[2])
    assert not [c for c in view["constraints"] if c["text"].startswith("library X")]


def test_item_trace_links_dispatch_inputs_to_outcomes(monkeypatch, tmp_path):
    """One swarm item's timeline: where it started (round, rungs, cap) and what its agent and reviewer said."""
    bb_dir, cid = _seed(monkeypatch, tmp_path)
    from common import blackboard as sbb
    sbb.post_fact(cid, "harness", "dispatch", {"item": "email", "round": 1, "rung": 0, "rungReason": "cheapest rung",
                                               "reviewRung": 0, "reviewRungReason": "no history", "capUsd": 2.5})
    sbb.post_fact(cid, "harness", "swarm_report", {"round": 1, "item": "email", "done": True, "summary": "built it",
                                                   "files": ["registry.py"], "accepted": True, "reviewNotes": "ok"})
    s, _, b = console.handle_get("/api/trace", {"run": [cid], "item": ["email"]}, bb_dir)
    kinds = [e["kind"] for e in json.loads(b)["timeline"]]
    assert s == 200 and kinds.index("dispatch") < kinds.index("swarm_report")
    text = " ".join(e["summary"] for e in json.loads(b)["timeline"])
    assert "started in round 1 on rung 0 (cheapest rung)" in text and "spend cap $2.50" in text
    assert "agent: done: built it (1 files); review accepted: ok" in text
    assert console.handle_get("/api/trace", {"run": [cid]}, bb_dir)[0] == 400


def test_learning_board_shows_every_retrospective_learning(monkeypatch, tmp_path):
    """Selecting the cross-run learnings run showed nothing: the board folded team ``lesson`` facts while
    retrospectives record ``learning`` facts (27 invisible learnings after run face0287)."""
    bb, cid = _seed(monkeypatch, tmp_path)
    from common import blackboard, retrospective
    for scope, key, text in (("process", "*", "slice a work item's write root to its criteria"),
                             ("repo", "/r", "Stats is declared once, in store/stats.go")):
        blackboard.post_fact(retrospective.LEARNINGS_RUN, "retrospective:face0287", retrospective.LEARNING_KIND,
                             {"scope": scope, "key": key, "text": text, "evidence": "face0287", "run": "face0287"})
    status, ctype, body = console.handle_get("/api/board", {"run": [retrospective.LEARNINGS_RUN]}, bb)
    v = json.loads(body)
    assert status == 200 and v["rollup"]["lessons"] == 2
    texts = [l["text"] for l in v["lessons"]]
    assert any(t.startswith("[repo:/r] Stats") for t in texts) and any(t.startswith("[process] slice") for t in texts)
    assert all(l["run"] == "face0287" for l in v["lessons"])
    # A team run's board is unchanged: its own lessons, not the learnings.
    status, ctype, body = console.handle_get("/api/board", {"run": [cid]}, bb)
    assert json.loads(body)["rollup"]["lessons"] == 1


# ───────── launch, list and drill into runs (the console as the operating surface) ─────────
class _FakeConductor:
    """A Conductor REST stand-in: records calls, answers search / get / start."""

    def __init__(self, runs=None, start_id="new-run-1", polldata=None):
        self.calls, self.runs, self.start_id, self.polldata = [], runs or {}, start_id, polldata or []

    def __call__(self, req):
        method, url = req.get_method(), req.full_url
        self.calls.append((method, url, json.loads(req.data) if req.data else None))
        if method == "GET" and "/tasks/queue/polldata" in url:
            return _Resp(self.polldata)
        if method == "GET" and "/workflow/search" in url:
            return _Resp({"results": list(self.runs.values())})
        if method == "GET" and "/workflow/" in url:
            wid = url.split("/workflow/")[1].split("?")[0]
            return _Resp(self.runs.get(wid, {}))
        if method == "POST":
            return _Resp(self.start_id)
        return _Resp({})


class _Resp:
    status = 200

    def __init__(self, obj):
        self.raw = (obj if isinstance(obj, str) else json.dumps(obj)).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.raw


def _swarm_run(cid="prog-1"):
    return {"workflowId": cid, "workflowName": "swarm", "workflowType": "swarm", "status": "RUNNING",
            "startTime": 1_700_000_000_000, "input": {"repoPath": "/work/resp-cache", "ceilingUsd": 150,
                                                       "description": "Build resp-cache: a Redis-style cache\nmore"},
            "output": {}, "tasks": []}


def test_swarm_run_list_titles_nests_children_and_falls_back_to_the_board(monkeypatch, tmp_path):
    bb, cid = _seed(monkeypatch, tmp_path)
    # A CI follow-up is a child swarm run of the run it follows.
    child = {"workflowId": "ci-1", "workflowType": "swarm", "status": "COMPLETED", "startTime": 1,
             "endTime": 2, "input": {"parentCorrelationId": "prog-1", "description": "fix CI"},
             "output": {"verdict": "DELIVERED", "spendUsd": 2.5}}
    fake = _FakeConductor({"prog-1": _swarm_run(), "ci-1": child})
    listed = console.list_swarm_runs(opener=fake, server_url="http://c/api")
    rows = {r["id"]: r for r in listed["items"]}
    assert rows["prog-1"]["title"] == "Build resp-cache: a Redis-style cache"  # first line of the ask
    assert rows["prog-1"]["repoName"] == "resp-cache" and rows["prog-1"]["ceilingUsd"] == 150
    assert rows["ci-1"]["parent"] == "prog-1"
    assert rows["ci-1"]["verdict"] == "DELIVERED" and rows["ci-1"]["spendUsd"] == 2.5
    assert "workflowType IN (swarm_coder,swarm)" in __import__("urllib.parse").parse.unquote(fake.calls[0][1])
    # Conductor unreachable: the endpoint still lists the runs on the board, and says why.
    monkeypatch.setenv("CONDUCTOR_SERVER_URL", "http://127.0.0.1:9/api")
    status, _, body = console.handle_get("/api/swarm-runs", {}, bb)
    out = json.loads(body)
    assert status == 200 and cid in [r["id"] for r in out["items"]] and "unreachable" in out["error"]


def test_launchers_come_from_the_catalog_and_launch_is_signed_and_validated(monkeypatch, tmp_path):
    bb, cid = _seed(monkeypatch, tmp_path)
    s, _, body = console.handle_get("/api/launchers", {}, bb)
    forms = {f["workflow"]: f for f in json.loads(body)["launchers"]}
    assert set(forms) == {"chore", "swarm_coder", "qa", "product", "deploy", "pr_review"}
    fields = {f["name"]: f for f in forms["swarm_coder"]["fields"]}
    assert "buildV2" not in fields
    # A link (issue, pull request, repository) or a local checkout with a request: neither field alone is
    # required, the pair is (checked at launch).
    assert fields["link"]["required"] is False and fields["repoPath"]["required"] is False
    assert fields["ceilingUsd"]["default"] == 60
    assert fields["maxRounds"]["advanced"] is True
    # Unsigned launches are refused like any other write.
    body = json.dumps({"workflow": "swarm", "values": {"repoPath": str(tmp_path), "description": "x"}}).encode()
    assert console.handle_post("/api/launch", body, bb)[0] == 401
    # Validation: a missing description, a repo that is not a directory, a workflow the console cannot start.
    fake = _FakeConductor()
    out = console.launch({"workflow": "swarm", "values": {"repoPath": str(tmp_path), "description": ""}},
                         author="human:a@b", opener=fake)
    assert out["ok"] is False and "Link or What to build" in out["error"]
    out = console.launch({"workflow": "swarm", "values": {}}, author="h", opener=fake)
    assert out["ok"] is False and "Link or Repo path" in out["error"]
    out = console.launch({"workflow": "swarm", "values": {"repoPath": str(tmp_path / "nope"),
                                                                "description": "build it"}}, author="h", opener=fake)
    assert out["ok"] is False and "not a directory" in out["error"]
    assert console.launch({"workflow": "pr_review", "values": {}}, author="h", opener=fake)["ok"] is False
    assert fake.calls == []  # nothing reached Conductor
    # A valid launch starts the workflow without a version and sends only changed optional fields.
    out = console.launch({"workflow": "swarm", "values": {
        "repoPath": str(tmp_path), "description": "build it", "ceilingUsd": 60, "maxWidth": 8}},
        author="human:a@b", opener=fake, server_url="http://c/api")
    assert out == {"ok": True, "run": "new-run-1", "workflow": "swarm_coder", "author": "human:a@b"}
    method, url, payload = fake.calls[-1]
    assert method == "POST" and url == "http://c/api/workflow"  # no version anywhere in the start
    # The result branch reads as what was asked for (the run id is appended by the workspace).
    assert payload == {"name": "swarm_coder", "input": {"repoPath": str(tmp_path), "description": "build it",
                                                       "maxWidth": 8, "branchName": "swarm/run"}}
    # From a link alone: no repository path or request needed, and the branch is named by intake (after
    # the issue), not by the console.
    out = console.launch({"workflow": "swarm", "values": {"link": "https://github.com/o/r/issues/7"}},
                         author="h", opener=fake)
    assert out["ok"] is True
    assert fake.calls[-1][2] == {"name": "swarm_coder", "input": {"link": "https://github.com/o/r/issues/7"}}


def test_whoami_names_the_actor_behind_a_token(monkeypatch, tmp_path):
    bb, cid = _seed(monkeypatch, tmp_path)
    s, _, b = console.handle_get("/api/whoami", {}, bb, headers=AUTH)
    assert s == 200 and json.loads(b)["email"] == "ops@example.com"
    assert console.handle_get("/api/whoami", {}, bb, headers={"Authorization": "Bearer nope"})[0] == 401


def test_add_actor_registers_a_private_token_the_console_accepts(monkeypatch, tmp_path):
    """Signing in to the console needed a hand-written actors.json; a new user had no way in."""
    path = tmp_path / "actors" / "actors.json"
    monkeypatch.setenv("SWARM_ACTORS_FILE", str(path))
    from common import actors
    token = actors.register("new@example.com", "New Person")
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    s, _, b = console.handle_get("/api/whoami", {}, None, headers={"Authorization": f"Bearer {token}"})
    assert s == 200 and json.loads(b) == {"name": "New Person", "email": "new@example.com", "authority": "human",
                                         "author": "human:new@example.com", "role": "USER"}
    second = actors.register("other@example.com")
    assert second != token and actors.resolve(token) and actors.resolve(second)["name"] == "other@example.com"
    import pytest
    with pytest.raises(ValueError):
        actors.register("not-an-email")


def test_a_failed_runs_snapshot_carries_why_it_failed():
    """Run R265 failed before planning (its directory was not a git repository); the board held
    nothing, so "why did it fail?" was answered "the snapshot does not say". The cause comes from
    Conductor: the run's reason and each failed task's, once per distinct reason."""
    import swarm_state
    err = "coding_agent: git -C /tmp/example rev-parse HEAD exited 128: fatal: not a git repository"
    wf = {"status": "FAILED", "reasonForIncompletion": "Task c181 failed with status: FAILED",
          "tasks": [{"referenceTaskName": "plan", "taskType": "coding_agent", "status": "FAILED",
                     "reasonForIncompletion": err}] * 4 + [{"referenceTaskName": "memory_read", "status": "COMPLETED"}]}
    f = swarm_state._failure(wf)
    assert f["status"] == "FAILED" and f["failedTasks"] == [
        {"task": "plan", "type": "coding_agent", "reason": err, "attempts": 4}]
    assert swarm_state._failure({"status": "RUNNING"}) is None
    snap = {"workflow": "swarm", "run": "face0265x", "phase": "finished (failed)", "teams": [],
            "activeAgents": [], "escalations": [], "spend": {"usd": 0, "ceilingUsd": 66}, "failure": f}
    assert "failed: coding_agent: git -C /tmp/example rev-parse HEAD" in swarm_state.summarize(snap)
    assert "lead with it" in swarm_state._ASK_SYSTEM


def test_a_run_that_did_not_deliver_is_retried_on_its_own_branch(monkeypatch, tmp_path):
    """Run R227 ended 0/6 and Conductor called it COMPLETED, so the console offered no Retry. An
    undelivered run is retried as a new run on its branch, with its report of what is left."""
    from common import git
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    git.git(repo, "branch", "swarm/x-prog")
    undelivered = {**_swarm_run("prog-i"), "status": "COMPLETED", "workflowName": "swarm",
                   "output": {"delivered": False, "verdict": "PROGRAM_INCOMPLETE", "report": "resp-reader blocked",
                              "sourceHandoff": {"branch": "swarm/x-prog", "sourceRepoPath": repo}}}
    undelivered["input"] = {**undelivered["input"], "repoPath": repo, "description": "Build a cache",
                            "ceilingUsd": 100, "branchName": "swarm/x"}
    actions = console.lifecycle_actions(undelivered)
    assert actions["retryUnfinished"] is True and actions["retry"] is False and actions["startOver"] is True
    delivered = {**undelivered, "output": {**undelivered["output"], "delivered": True}}
    assert console.lifecycle_actions(delivered)["retryUnfinished"] is False
    child = {**undelivered, "workflowName": "swarm", "input": {"parentCorrelationId": "p"}}
    assert console.lifecycle_actions(child)["retryUnfinished"] is False
    # A product run says INCOMPLETE in its verdict and has no `delivered` at all: it can be continued too
    # (product run R214, 2026-12-04).
    product_run = {**undelivered, "workflowName": "product", "output": {"verdict": "INCOMPLETE", "report": "r"}}
    assert console.lifecycle_actions(product_run)["retryUnfinished"] is True

    fake = _FakeConductor({"prog-i": undelivered, "prog-d": delivered}, start_id="retry-1")
    out = console.retry_run("prog-i", opener=fake, server_url="http://c/api")
    assert out == {"ok": True, "run": "retry-1", "from": "prog-i", "workflow": "swarm_coder"}
    method, url, body = fake.calls[-1]
    assert (method, url) == ("POST", "http://c/api/workflow") and body["correlationId"] == "continue:prog-i"
    assert body["name"] == "swarm_coder" and body["input"]["ceilingUsd"] == 100
    text = body["input"]["description"]
    assert "Build a cache" in text and "resp-reader blocked" in text and "swarm/x-prog" in text
    assert body["input"]["repoPath"] != repo and git._current_branch(body["input"]["repoPath"]) == "swarm/x-prog"
    assert not any("/retry" in c[1] for c in fake.calls)  # Conductor refuses a retry of a COMPLETED run
    assert "did not deliver" in console.retry_run("prog-d", opener=fake, server_url="http://c/api")["error"]

    # Nothing landed (the plan was rejected): there is no branch to keep, so it starts afresh.
    planless = {**undelivered, "output": {"delivered": False, "verdict": "PROGRAM_PLAN_REJECTED"}}
    fake = _FakeConductor({"prog-p": planless}, start_id="retry-2")
    out = console.retry_run("prog-p", opener=fake, server_url="http://c/api")
    assert out["ok"] is True and fake.calls[-1][2]["input"]["description"] == "Build a cache"


def test_a_run_whose_gate_could_not_run_a_probe_is_resumed_from_that_step():
    """The gate ended a run for a finding it could not run, and the board offered only a new repair run with a fresh
    budget. The gate now settles such a finding in the run, so a run an earlier gate ended is resumed in place: its
    fold reads the recorded reproductions again and carries on (run R163, 2026-12-12)."""
    gate = {"taskDefName": "swarm_gate", "referenceTaskName": "gate__3", "status": "FAILED_WITH_TERMINAL_ERROR",
            "outputData": {"blocking": [], "unresolved": [{"id": "v1", "why": "pytest: not found on PATH"}]}}
    wf = {**_swarm_run("prior"), "status": "FAILED", "tasks": [gate]}
    fake = _FakeConductor({"prior": wf})
    actions = console.lifecycle_actions(wf)
    assert actions["retry"] and "recoverVerification" not in actions
    assert console.retry_run("prior", opener=fake, server_url="http://c/api") == {"ok": True, "run": "prior"}
    posts = [url for method, url, _ in fake.calls if method == "POST"]
    assert len(posts) == 1 and "/workflow/prior/retry" in posts[0]


def test_retrying_a_failed_run_needs_no_conductor_sdk(monkeypatch):
    """The console runs on its own virtualenv, which has no Conductor SDK. Its Retry asked the workers' recovery
    whether the failure was a payload limit, and that read a constant from common/results.py, which imports the SDK:
    every Retry of a failed run from the board raised ModuleNotFoundError, while this suite, whose virtualenv has both
    sets of dependencies, passed (run R163, 2026-12-13)."""
    import sys
    for name in [m for m in sys.modules if m == "conductor" or m.startswith("conductor.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "conductor", None)  # importing it now fails, as on console/.venv
    for name in ("common.results", "common.run_recovery"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    wf = {**_swarm_run("prior"), "status": "FAILED", "reasonForIncompletion": "swarm_gate: a step failed",
          "tasks": [{"taskDefName": "swarm_gate", "referenceTaskName": "gate__3", "status": "FAILED"}]}
    fake = _FakeConductor({"prior": wf})
    assert console.retry_run("prior", opener=fake, server_url="http://c/api") == {"ok": True, "run": "prior"}
    assert "common.results" not in sys.modules


def test_finished_runs_offer_retry_start_over_and_run_again(monkeypatch, tmp_path):
    """Retry resumes the same run from the failed step; start over is a NEW run with the same input,
    because Conductor's restart reuses the run id and the board is keyed by it (old items, spend twice)."""
    failed = {**_swarm_run("prog-f"), "status": "FAILED", "workflowName": "swarm"}
    assert console.lifecycle_actions(failed) == {"retry": True, "retryUnfinished": False, "startOver": True, "editAndRun": True}
    assert console.lifecycle_actions({**failed, "status": "TERMINATED"})["retry"] is True
    done = {**failed, "status": "COMPLETED"}
    assert console.lifecycle_actions(done) == {"retry": False, "retryUnfinished": False, "startOver": True, "editAndRun": True}
    assert console.lifecycle_actions({**failed, "status": "RUNNING"}) == {
        "retry": False, "retryUnfinished": False, "startOver": False, "editAndRun": False}
    child = {**failed, "workflowName": "swarm", "input": {"parentCorrelationId": "prog-f"}}
    assert console.lifecycle_actions(child) == {"retry": False, "retryUnfinished": False, "startOver": False, "editAndRun": False}

    repo = tmp_path / "repo"
    repo.mkdir()
    failed["input"] = {**failed["input"], "repoPath": str(repo)}
    fake = _FakeConductor({"prog-f": failed, "prog-r": {**failed, "workflowId": "prog-r", "status": "RUNNING"}},
                          start_id="prog-new")
    assert console.retry_run("prog-f", opener=fake, server_url="http://c/api") == {"ok": True, "run": "prog-f"}
    assert fake.calls[-1][:2] == ("POST", "http://c/api/workflow/prog-f/retry?resumeSubworkflowTasks=false")
    refused = console.retry_run("prog-r", opener=fake, server_url="http://c/api")
    assert refused["ok"] is False and "running" in refused["error"]
    out = console.start_over("prog-f", opener=fake, server_url="http://c/api")
    assert out == {"ok": True, "run": "prog-new", "from": "prog-f", "workflow": "swarm_coder"}
    method, url, body = fake.calls[-1]
    assert method == "POST" and url == "http://c/api/workflow" and body == {"name": "swarm_coder",
                                                                            "input": failed["input"]}
    # The run view tells the page which actions apply and hands it the input to prefill a new run.
    bb, cid = _seed(monkeypatch, tmp_path)
    v = console.run_view("prog-f", blackboard_dir=bb, opener=fake, server_url="http://c/api")
    assert v["actions"]["retry"] is True and v["workflowInput"]["description"].startswith("Build resp-cache")
    # Both are signed writes.
    assert console.handle_post("/api/retry", b'{"run":"prog-f"}', bb)[0] == 401
    assert console.handle_post("/api/start-over", b'{"run":"prog-f"}', bb)[0] == 401


def _git(repo, *args):
    import subprocess
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _delivered_repo(tmp_path):
    """A repository after a run: master untouched, the run's branch one commit ahead, still checked out
    in the run's worktree (as a finished run left it before the release step existed)."""
    repo = tmp_path / "pg"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "master")
    (repo / "README.md").write_text("pg\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    wt = repo / ".cc-worktrees" / "run-prog-done"
    _git(repo, "worktree", "add", "-b", "swarm/pg-database-progdone", str(wt))
    (wt / "db.py").write_text("print('db')\n")
    _git(wt, "add", ".")
    _git(wt, "commit", "-m", "the database")
    done = {"workflowId": "prog-done", "workflowName": "swarm", "workflowType": "swarm",
            "status": "COMPLETED", "input": {"repoPath": str(repo), "description": "Build a pg database"},
            "output": {"verdict": "DELIVERED", "report": "Built the database.\n\nDetails.", "sourceHandoff": {
                "sourceRepoPath": str(repo), "repoPath": str(wt), "branch": "swarm/pg-database-progdone",
                "originalBranch": "master"}}, "tasks": []}
    return repo, wt, done


def test_a_finished_runs_result_is_its_branch_with_what_comes_next(monkeypatch, tmp_path):
    """The work of a finished run is a branch; the run page shows it and what can be done with it."""
    repo, wt, done = _delivered_repo(tmp_path)
    fake = _FakeConductor({"prog-done": done})
    r = console.run_result(done, opener=fake, server_url="http://c/api")
    assert (r["branch"], r["base"], r["commits"], r["files"], r["merged"]) == (
        "swarm/pg-database-progdone", "master", 1, 1, False)
    # No remote: continue and merge apply, a pull request does not.
    assert r["actions"] == {"continue": True, "pullRequest": False, "merge": True}
    assert r["remote"] is None
    _git(repo, "remote", "add", "origin", "https://github.com/acme/pg.git")
    r = console.run_result(done, opener=fake, server_url="http://c/api")
    assert r["actions"]["pullRequest"] is True and r["remote"]["github"] == "acme/pg"
    assert console.run_result({**done, "status": "RUNNING"}, opener=fake)["actions"] == {
        "continue": False, "pullRequest": False, "merge": False}


def test_continue_builds_a_follow_up_run_on_the_finished_runs_branch(monkeypatch, tmp_path):
    repo, wt, done = _delivered_repo(tmp_path)
    fake = _FakeConductor({"prog-done": done}, start_id="prog-next")
    out = console.launch({"workflow": "swarm", "continueFrom": "prog-done",
                          "values": {"repoPath": "/ignored", "description": "Add docs for the wire protocol"}},
                         author="human:a@b", opener=fake, server_url="http://c/api")
    follow = repo / ".cc-worktrees" / "continue-swarm-pg-database-progdone"
    assert out["ok"] is True and out["continues"] == "prog-done" and out["repoPath"] == str(follow)
    # The finished run's checkout let go of the branch; the follow-up's checkout holds it.
    assert not wt.exists() and (follow / "db.py").exists()
    assert _git(follow, "branch", "--show-current") == "swarm/pg-database-progdone"
    method, url, start = fake.calls[-1]
    assert url == "http://c/api/workflow" and start["correlationId"] == "continue:prog-done"
    assert start["input"]["repoPath"] == str(follow)
    assert start["input"]["description"].startswith("Follow-up to an earlier swarm run")
    # A continuation of a continuation keeps one preamble, never a nested one.
    nested = console._follow_up(start["input"]["description"], {"workflowName": "swarm", "input": {"description": "x"}}, "b2")
    assert nested.count("Follow-up to an earlier swarm run") == 1 and "on branch b2" in nested
    assert start["input"]["description"].endswith("Add docs for the wire protocol")
    assert start["input"]["branchName"] == "swarm/docs-wire-protocol"
    # A running run cannot be continued yet; the reason is said.
    fake.runs["prog-run"] = {**done, "workflowId": "prog-run", "status": "RUNNING"}
    out = console.launch({"workflow": "swarm", "continueFrom": "prog-run",
                          "values": {"repoPath": str(repo), "description": "more"}}, author="h", opener=fake)
    assert out["ok"] is False and "still working" in out["error"]
    # The follow-up's result names the run it continues. Its work merges, and its pull request goes, where the line of
    # work started (master): its branch carries the earlier run's work too.
    nxt = {**done, "workflowId": "prog-next", "correlationId": "continue:prog-done", "output": {"sourceHandoff": {
        "sourceRepoPath": str(follow), "branch": "swarm/docs-wire-protocol-prognext",
        "originalBranch": "swarm/pg-database-progdone"}}}
    _git(follow, "checkout", "-q", "-b", "swarm/docs-wire-protocol-prognext")
    (follow / "WIRE.md").write_text("the wire protocol\n")
    _git(follow, "add", ".")
    _git(follow, "commit", "-m", "docs")
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert [x["id"] for x in r["lineage"]] == ["prog-done"]
    assert (r["base"], r["chainBase"], r["prBase"]) == ("master", "master", "master")
    assert r["actions"]["merge"] is True and "mergeChain" not in r["actions"]
    assert console._run_row(nxt)["continues"] == "prog-done"


def test_ship_merges_locally_or_opens_a_pull_request(monkeypatch, tmp_path):
    repo, wt, done = _delivered_repo(tmp_path)
    fake = _FakeConductor({"prog-done": done}, start_id="ship-1")
    assert console.ship_run("prog-done", "pr", author="h", opener=fake)["ok"] is False  # no remote
    out = console.ship_run("prog-done", "merge", author="human:a@b", opener=fake, server_url="http://c/api")
    assert out["ok"] is True and out["fastForward"] is True and out["into"] == "master"
    assert (repo / "db.py").exists()  # master's checkout moved forward with the work
    r = console.run_result(done, opener=fake, server_url="http://c/api")
    assert r["merged"] is True and r["actions"]["merge"] is False
    assert console.ship_run("prog-done", "merge", author="h", opener=fake)["ok"] is False

    repo2, _, done2 = _delivered_repo(tmp_path / "two")
    _git(repo2, "remote", "add", "origin", "git@github.com:acme/pg.git")
    fake = _FakeConductor({"prog-done": done2}, start_id="ship-2")
    out = console.ship_run("prog-done", "pr", author="human:a@b", opener=fake, server_url="http://c/api")
    assert out == {"ok": True, "how": "pr", "run": "ship-2", "author": "human:a@b"}
    method, url, start = fake.calls[-1]
    assert url == "http://c/api/workflow" and start["name"] == "ship_run"
    assert start["correlationId"] == "ship:prog-done"
    head = _git(repo2, "rev-parse", "swarm/pg-database-progdone")
    assert start["input"] == {"repoPath": str(repo2), "branch": "swarm/pg-database-progdone", "head": head, "base": "master",
                              "title": "Build a pg database", "summary": "Built the database.", "remote": "origin",
                              "pushBase": ""}
    # An uncommitted change to a file the run did not touch does not stop the merge and is still there after it.
    repo3, _, done3 = _delivered_repo(tmp_path / "three")
    (repo3 / "README.md").write_text("local edit\n")
    out = console.ship_run("prog-done", "merge", author="h", opener=_FakeConductor({"prog-done": done3}))
    assert out["ok"] and out["carried"] == ["README.md"] and (repo3 / "db.py").exists()
    assert (repo3 / "README.md").read_text() == "local edit\n"
    # An uncommitted change to a file the run also changed stops it, naming the file, until it is set aside.
    repo4, wt4, done4 = _delivered_repo(tmp_path / "four")
    (wt4 / "README.md").write_text("pg, with a database\n")
    _git(wt4, "commit", "-am", "readme")
    (repo4 / "README.md").write_text("my notes\n")
    fake4 = _FakeConductor({"prog-done": done4})
    out = console.ship_run("prog-done", "merge", author="h", opener=fake4)
    assert out["ok"] is False and out["blockedBy"] == ["README.md"] and "this run also changed: README.md" in out["error"]
    assert (repo4 / "README.md").read_text() == "my notes\n" and not (repo4 / "db.py").exists()
    out = console.ship_run("prog-done", "merge", author="h", set_aside=True, opener=fake4)
    assert out["ok"] and out["setAside"] == ["README.md"] and out["stash"] == "before merging swarm/pg-database-progdone"
    assert (repo4 / "README.md").read_text() == "pg, with a database\n" and (repo4 / "db.py").exists()
    assert "my notes" in _git(repo4, "stash", "show", "-p", "stash@{0}")
    assert console.handle_post("/api/ship", b'{"run":"prog-done","how":"merge"}', None)[0] == 401


def _delivered_with_harness(tmp_path):
    """A delivered run whose branch also carries the factory's own files, as every run's does."""
    repo, wt, done = _delivered_repo(tmp_path)
    (wt / ".cc").mkdir()
    (wt / ".cc" / "checks.json").write_text('[{"id": "db"}]\n')
    (wt / ".conductor-code").mkdir()
    (wt / ".conductor-code" / "repo_memory.json").write_text("{}\n")
    _git(wt, "add", ".")
    _git(wt, "commit", "-m", "the checks")
    return repo, wt, done, _git(repo, "rev-parse", "swarm/pg-database-progdone")


def test_a_pull_request_from_the_console_leaves_the_harness_files_out_and_keeps_them_at_the_harness_ref(tmp_path):
    from common import git
    repo, wt, done, full = _delivered_with_harness(tmp_path)
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    _git(repo, "remote", "add", "origin", "git@github.com:acme/pg.git")
    _git(repo, "remote", "set-url", "--push", "origin", str(remote))  # never GitHub: a local bare repository
    fake = _FakeConductor({"prog-done": done}, start_id="ship-1")
    assert console.ship_run("prog-done", "pr", author="h", opener=fake, server_url="http://c/api")["ok"] is True
    start = fake.calls[-1][2]["input"]
    # What ship_run's git_push does with that input: push exactly the commit it names.
    git.push(start["repoPath"], branch_name=start["branch"], remote=start["remote"], set_upstream=False,
             expected_head=start["head"])
    pushed = _git(remote, "rev-parse", "refs/heads/swarm/pg-database-progdone")
    assert pushed == start["head"] != full
    assert _git(repo, "diff", "--name-only", "master", pushed) == "db.py"
    assert _git(repo, "rev-parse", "refs/conductor/prog-don/harness") == full
    assert _git(wt, "status", "--porcelain") == ""  # the run's worktree moved with its branch


def test_a_pull_request_conductor_refuses_to_start_leaves_the_runs_branch_as_it_was(tmp_path, monkeypatch):
    repo, wt, done, full = _delivered_with_harness(tmp_path)
    _git(repo, "remote", "add", "origin", "git@github.com:acme/pg.git")
    real = console._conductor
    refuse = lambda method, path, *a, **k: ((500, {"message": "server down"}) if method == "POST"  # noqa: E731
                                            else real(method, path, *a, **k))
    monkeypatch.setattr(console, "_conductor", refuse)
    out = console.ship_run("prog-done", "pr", author="h", opener=_FakeConductor({"prog-done": done}),
                           server_url="http://c/api")
    assert out["ok"] is False and "server down" in out["error"]
    assert _git(repo, "rev-parse", "swarm/pg-database-progdone") == full and (wt / ".cc" / "checks.json").exists()
    assert _git(wt, "status", "--porcelain") == ""


def test_publish_harness_files_keeps_them_in_the_consoles_pull_request(tmp_path):
    repo, _, done, full = _delivered_with_harness(tmp_path)
    _git(repo, "remote", "add", "origin", "git@github.com:acme/pg.git")
    done["input"]["publishHarnessFiles"] = True
    fake = _FakeConductor({"prog-done": done}, start_id="ship-1")
    assert console.ship_run("prog-done", "pr", author="h", opener=fake, server_url="http://c/api")["ok"] is True
    assert fake.calls[-1][2]["input"]["head"] == full
    assert _git(repo, "rev-parse", "swarm/pg-database-progdone") == full
    assert _git(repo, "for-each-ref", "refs/conductor") == ""


def test_merge_from_the_console_leaves_the_harness_files_out_of_the_target_branch(tmp_path):
    repo, _, done, full = _delivered_with_harness(tmp_path)
    fake = _FakeConductor({"prog-done": done})
    out = console.ship_run("prog-done", "merge", author="h", opener=fake, server_url="http://c/api")
    assert out["ok"] is True and out["into"] == "master"
    assert (repo / "db.py").exists() and not (repo / ".cc").exists() and not (repo / ".conductor-code").exists()
    assert _git(repo, "ls-tree", "-r", "--name-only", "master") == "README.md\ndb.py"
    assert _git(repo, "rev-parse", "refs/conductor/prog-don/harness") == full
    r = console.run_result(done, opener=fake, server_url="http://c/api")
    assert r["merged"] is True and r["actions"]["merge"] is False
    # The run's own commit, from before its harness files were left out, still reads as merged once its branch is gone.
    _git(repo, "worktree", "remove", str(repo / ".cc-worktrees" / "run-prog-done"))
    _git(repo, "branch", "-D", "swarm/pg-database-progdone")
    assert console.continuation_target(str(repo), "swarm/pg-database-progdone", full) == (str(repo), True)


def test_a_refused_merge_leaves_the_runs_branch_as_it_was(tmp_path):
    repo, wt, done, full = _delivered_with_harness(tmp_path)
    (wt / "README.md").write_text("pg, with a database\n")
    _git(wt, "commit", "-am", "readme")
    full = _git(repo, "rev-parse", "swarm/pg-database-progdone")
    (repo / "README.md").write_text("my notes\n")
    out = console.ship_run("prog-done", "merge", author="h", opener=_FakeConductor({"prog-done": done}))
    assert out["ok"] is False and out["blockedBy"] == ["README.md"]
    assert _git(repo, "rev-parse", "swarm/pg-database-progdone") == full and (wt / ".cc" / "checks.json").exists()


def test_only_a_builds_branch_loses_its_harness_files_a_qa_runs_tests_are_its_work(tmp_path):
    repo, _, done, full = _delivered_with_harness(tmp_path)
    _git(repo, "remote", "add", "origin", "git@github.com:acme/pg.git")
    done = {**done, "workflowName": "qa", "workflowType": "qa"}
    fake = _FakeConductor({"prog-done": done}, start_id="ship-1")
    assert console.ship_run("prog-done", "pr", author="h", opener=fake, server_url="http://c/api")["ok"] is True
    assert fake.calls[-1][2]["input"]["head"] == full


@pytest.mark.parametrize("how", ["merge", "pr"])
def test_a_follow_up_after_the_console_published_a_run_restores_its_harness_files(tmp_path, how):
    from swarm.tasks import _restore_harness_files
    repo, _, done, _full = _delivered_with_harness(tmp_path)
    _git(repo, "remote", "add", "origin", "git@github.com:acme/pg.git")
    fake = _FakeConductor({"prog-done": done}, start_id="prog-next")
    assert console.ship_run("prog-done", how, author="h", opener=fake, server_url="http://c/api")["ok"] is True
    out = console.launch({"workflow": "swarm", "continueFrom": "prog-done",
                          "values": {"repoPath": "/ignored", "description": "Add docs"}},
                         author="h", opener=fake, server_url="http://c/api")
    assert out["ok"] is True
    start = fake.calls[-1][2]["input"]
    assert start["restoreHarnessFrom"] == "refs/conductor/prog-don/harness"
    # What swarm_setup does with it: a clone of the follow-up's repository, then the harness files brought back.
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", "--no-local", start["repoPath"], str(work))
    assert not (work / ".cc").exists() and (work / "db.py").exists()
    _restore_harness_files(str(work), start["repoPath"], start["restoreHarnessFrom"])
    assert (work / ".cc" / "checks.json").read_text() == '[{"id": "db"}]\n'
    assert (work / ".conductor-code" / "repo_memory.json").exists()


def _set_role(data: dict, profile: str, role: str, tier, *, agent: str, model: str) -> dict:
    """A copy of ``data`` with one role (or one tier of it) set to ``agent``/``model``."""
    out = json.loads(json.dumps(data))
    cfg = out.setdefault("profiles", {}).setdefault(profile, {}).setdefault("roles", {}).setdefault(role, {})
    if tier is None:
        cfg.update({"agent": agent, "model": model})
    else:
        tiers = cfg.setdefault("tiers", [])
        while len(tiers) <= tier:
            tiers.append({})
        tiers[tier] = {**tiers[tier], "agent": agent, "model": model}
    return out


def test_settings_edit_the_model_policy_every_launch_uses(monkeypatch, tmp_path):
    """The model policy edited in the console is the user's model policy file, validated by the workers' own
    rules, and a console launch carries it (it used to start runs with no policy at all)."""
    v = console.settings_view()
    pol = v["models"]
    assert pol["path"].endswith("model-profiles/models.json") and pol["problems"] == []
    assert "code" in v["roles"] and "claude" in v["backends"] and "claude-opus-4-8" in v["knownModels"]
    # The page also says where the learnings are kept and how many every run reads.
    assert v["learnings"]["ok"] and v["learnings"]["where"].startswith("files under ") and v["learnings"]["live"] == 0
    data = _set_role(pol["data"], "anthropic-standard", "code", 1, agent="claude", model="claude-opus-5-5")
    # A backend that cannot run the model is refused with the workers' reason; nothing is written.
    bad = _set_role(data, "anthropic-standard", "plan", None, agent="codex", model="claude-opus-4-8")
    out = console.save_models({"data": bad, "sha256": pol["sha256"]})
    assert out["ok"] is False and "mismatch" in out["error"]
    assert console.save_models({"data": {**data, "defaultProfile": "nope"}, "sha256": pol["sha256"]})["ok"] is False
    out = console.save_models({"data": data, "sha256": pol["sha256"]})
    assert out["ok"] is True
    # A save over a policy that changed since it was loaded is refused rather than lost.
    stale = console.save_models({"data": data, "sha256": pol["sha256"]})
    assert stale["ok"] is False and "changed since you opened it" in stale["error"]
    s, _, b = console.handle_post("/api/models", json.dumps({"data": data}).encode(), None)
    assert s == 401  # signed writes only
    fake = _FakeConductor()
    out = console.launch({"workflow": "swarm", "values": {"repoPath": str(tmp_path), "description": "x y"}},
                         author="h", opener=fake, server_url="http://c/api")
    sent = fake.calls[-1][2]["input"]
    assert out["ok"] and sent["modelProfile"] == "anthropic-standard"
    assert sent["modelPolicy"]["profiles"]["anthropic-standard"]["roles"]["code"]["tiers"][1]["model"] == "claude-opus-5-5"
    assert sent["modelPolicySource"].startswith("user:")


def test_settings_list_every_built_in_prompt_and_where_it_runs():
    b = {x["key"]: x for x in console.settings_view()["builtins"]}
    assert "swarm" in b["swarm_plan"]["usedBy"] and "swarm_item" in b["swarm_review_item"]["usedBy"]
    assert "swarm" in b["swarm_work"]["usedBy"] and "swarm" in b["architect_decide"]["usedBy"]
    assert b["swarm_work"]["repoOverride"] == ".conductor/swarm_work.md"
    assert "senior code reviewer" in b["pr_review"]["body"] and "pr_review" in b["pr_review"]["usedBy"]
    assert all(x["body"].strip() for x in b.values()) and all(x["usedBy"] for x in b.values())


def test_ci_progress_and_its_final_result_survive_a_full_timeline(monkeypatch):
    import live
    monkeypatch.setattr(live, "_MAX_STEPS", 1)
    ci = {"referenceTaskName": "ci", "taskType": "swarm_ci", "status": "SCHEDULED",
          "inputData": {"pullRequest": {"number": 18, "url": "https://github.com/acme/app/pull/18"}}}
    wf = {"tasks": [{"taskType": "swarm_setup", "status": "COMPLETED"}, ci]}
    def latest():
        return live.collect(wf, lambda _: {})["steps"][-1]
    assert latest()["ciStatus"] == "Waiting for GitHub checks"
    ci["outputData"] = {"progress": "CI on #18: 4 of 9 checks finished (45s)"}
    assert latest()["ciStatus"] == "4 of 9 checks finished"
    assert latest()["checksUrl"] == "https://github.com/acme/app/pull/18/checks"
    ci.update(status="COMPLETED", outputData={"state": "red"})
    assert latest()["ciStatus"] == "CI failed"


def test_a_recent_file_read_is_not_replaced_by_an_older_shell_command():
    import live
    task = {"taskType": "coding_agent", "referenceTaskName": "rule__1", "status": "IN_PROGRESS",
            "outputData": {"numTurns": 25, "turns": [{"commands": ["git status"], "tools": ["run_command"]},
                                                     {"commands": [], "tools": ["view_file"]}]}}
    session = live.collect({"workflowId": "run", "tasks": [task]}, lambda _: {})["running"][0]
    assert session["lastAction"] == "Read file (path not recorded)" and session["toolCalls"] is None
    task["outputData"].update(toolCalls=25)
    task["outputData"]["turns"][-1]["commands"] = ["Read src/main.ts:800"]
    session = live.collect({"workflowId": "run", "tasks": [task]}, lambda _: {})["running"][0]
    assert session["toolCalls"] == 25 and "Read src/main.ts:800" in live.phrase({"running": [session]})


def test_run_view_shows_every_agent_session_and_step_of_the_run_and_its_items(monkeypatch, tmp_path):
    """Through a four-minute Codex build the page read "Agents working: 0": a Codex session posts no
    per-tool activity on the board. The orchestrator knows: the run view walks the run and its child
    runs, lists every agent session with its role, item, elapsed and last commands, and every step with
    its timing (run R283)."""
    import time as _t
    bb, cid = _seed(monkeypatch, tmp_path)
    now = _t.time()
    ms = lambda s: int((now - s) * 1000)  # noqa: E731
    parent = {**_swarm_run(cid), "tasks": [
        {"referenceTaskName": "plan", "taskType": "coding_agent", "status": "COMPLETED",
         "startTime": ms(600), "endTime": ms(550), "inputData": {"templateKey": "swarm_plan"},
         "outputData": {"costUsd": 0.1, "numTurns": 3, "tokenUsed": 1000, "turns": []}},
        {"referenceTaskName": "alpha", "taskType": "SUB_WORKFLOW", "status": "IN_PROGRESS",
         "startTime": ms(300), "subWorkflowId": "item-1"},
    ]}
    item = {"workflowId": "item-1", "workflowName": "swarm_item", "status": "RUNNING", "input": {"item": {"id": "alpha"}}, "tasks": [
        {"referenceTaskName": "prep", "taskType": "SIMPLE", "status": "COMPLETED", "startTime": ms(300), "endTime": ms(299)},
        {"referenceTaskName": "implement", "taskType": "coding_agent", "status": "IN_PROGRESS", "startTime": ms(290), "updateTime": ms(3),
         "inputData": {"templateKey": "swarm_work", "feedbackItem": "alpha"},
         "outputData": {"numTurns": 1, "tokenUsed": 455000, "turns": [
             {"turn": 1, "commands": ["$ npm install", "edit src/calculator.js"], "text": "Creating the parser from scratch"}]}},
    ]}
    fake = _FakeConductor({cid: parent, "item-1": item})
    v = console.run_view(cid, blackboard_dir=bb, opener=fake, server_url="http://c/api")
    live = v["live"]
    assert [(s["role"], s["item"], s["status"]) for s in live["sessions"]] == [
        ("architect (planning)", "", "done"), ("implementer", "alpha", "running")]
    impl = live["sessions"][1]
    assert impl["lastCommands"] == ["$ npm install", "edit src/calculator.js"] and impl["commands"] == 2 and impl["tokens"] == 455000
    assert 285 <= impl["seconds"] <= 295 and impl["run"] == "item-1" and "parser" in impl["lastText"]
    assert [r["role"] for r in live["roles"]] == ["implementer", "architect (planning)"] and live["roles"][0]["running"] == 1
    steps = [(s["ref"], s["depth"], s["status"]) for s in live["steps"]]
    assert steps == [("plan", 0, "done"), ("alpha", 0, "running"), ("prep", 1, "done"), ("implement", 1, "running")]
    assert next(s for s in live["steps"] if s["ref"] == "implement")["item"] == "alpha"
    # The snapshot's working agents include the Codex session (no board activity), and the phase says what it does.
    agents = v["snapshot"]["activeAgents"]
    assert [(a["item"], a["role"]) for a in agents] == [("alpha", "implementer")] and agents[0]["toolCalls"] == 2
    assert "implementer on alpha for 4 min, 2 commands: Creating the parser" in v["snapshot"]["phase"]
    # Without Conductor there is nothing live, and the page still renders.
    v2 = console.run_view(cid, blackboard_dir=bb, opener=_FakeConductor({}), server_url="http://c/api")
    assert v2["live"] == {"sessions": [], "steps": [], "running": [], "roles": []}


def test_a_finished_run_whose_verdict_the_search_index_mangled_is_read_back_as_json(monkeypatch, tmp_path):
    """Conductor's search index serialises the output as Map.toString(); a check's output tail holding
    a brace ended the parse before `verdict`, and the delivered run R158 was listed red."""
    _seed(monkeypatch, tmp_path)
    mangled = "{needs=[], checks=[{id=docs, tail=a } b}], verdict=PROGRAM_DELIVERED, spendUsd=8.5}"
    searched = {"workflowId": "prog-9", "workflowType": "swarm", "status": "COMPLETED", "startTime": 1,
                "endTime": 2, "input": "{repoPath=/work/app}", "output": mangled}
    full = {**searched, "input": {"repoPath": "/work/app"},
            "output": {"verdict": "PROGRAM_DELIVERED", "spendUsd": 8.5}}

    class Fake(_FakeConductor):
        def __call__(self, req):
            if "/workflow/search" in req.full_url:
                self.calls.append(("GET", req.full_url, None))
                return _Resp({"results": [searched]})
            return super().__call__(req)

    fake = Fake({"prog-9": full})
    console._FINISHED_OUTPUT.clear()
    rows = {r["id"]: r for r in console.list_swarm_runs(opener=fake, server_url="http://c/api")["items"]}
    assert rows["prog-9"]["verdict"] == "PROGRAM_DELIVERED" and rows["prog-9"]["spendUsd"] == 8.5
    console.list_swarm_runs(opener=fake, server_url="http://c/api")
    assert sum(1 for c in fake.calls if "/workflow/prog-9" in c[1]) == 1  # read once, then remembered


def test_an_approver_decides_a_permission_request_through_the_api(monkeypatch, tmp_path):
    """docs/PERMISSIONS.md: pending requests are listed, and a signed actor (a person or an agent) decides one;
    the decision is recorded as that actor and the request is no longer pending."""
    bb, cid = _seed(monkeypatch, tmp_path)
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "home"))
    from common import permissions
    out = permissions.submit(cid, 1, [{"kind": "network", "target": "api.example.com", "why": "the client calls it"}],
                             workdir=str(tmp_path), repo_key="github:o/r")
    rid = out["pending"][0]["id"]
    s, _, body = console.handle_get("/api/permissions", {"run": [cid]}, bb)
    assert s == 200 and [r["id"] for r in json.loads(body)["pending"]] == [rid]
    payload = json.dumps({"run": cid, "id": rid, "decision": "grant", "note": "fine"}).encode()
    assert console.handle_post("/api/permissions/decide", payload, bb)[0] == 401  # unsigned: refused
    s, _, body = console.handle_post("/api/permissions/decide", payload, bb, headers=AUTH)
    assert s == 200 and json.loads(body)["decision"]["by"] == "human:ops@example.com"
    s, _, body = console.handle_post("/api/permissions/decide", payload, bb, headers=AUTH)
    assert s == 400 and "already decided" in json.loads(body)["error"]
    view = json.loads(console.handle_get("/api/permissions", {"run": [cid]}, bb)[2])
    assert view["pending"] == [] and view["decided"][0]["note"] == "fine"


def test_the_permission_api_reads_the_workers_board_before_any_run_page_was_opened(monkeypatch, tmp_path):
    """An approver agent calls only the API: the board must be located for it, not left to the first page
    view (a fresh console listed nothing pending while a run waited, run R005)."""
    bb, cid = _seed(monkeypatch, tmp_path)
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "home"))
    from common import permissions
    permissions.submit(cid, 1, [{"kind": "decision", "target": "rename the CLI", "why": "public"}],
                       workdir=str(tmp_path), repo_key="k")
    monkeypatch.delenv("SWARM_BLACKBOARD_DIR")
    pending = json.loads(console.handle_get("/api/permissions", {"run": [cid]}, bb)[2])["pending"]
    assert [r["target"] for r in pending] == ["rename the CLI"]


# ───────────────────────── the QA area (docs/QA.md) ───────────────────────────
def _qa_row(wid, *, status="COMPLETED", verdict="QA_FINDINGS", tested=""):
    return {"workflowId": wid, "workflowType": "qa", "status": status, "startTime": "2026-11-19T20:00:00Z",
            "correlationId": f"qa:{tested}" if tested else "",
            "input": {"repoPath": "/work/notes/.cc-worktrees/continue-swarm-notes-1a2b3c4d" if tested else "/work/notes",
                      "description": "Look at the save path", "targetUrl": "", "ceilingUsd": 40},
            "output": {"verdict": verdict, "report": "QA_FINDINGS: 3 confirmed; 12 test(s) passed; suites run: functional, chaos",
                       "spendUsd": 12.4} if status == "COMPLETED" else {}}


def test_qa_is_its_own_area_never_listed_with_the_builds(monkeypatch, tmp_path):
    bb, _cid = _seed(monkeypatch, tmp_path)
    fake = _FakeConductor(runs={"q1": _qa_row("q1", tested="build-9")})
    rows = console.list_swarm_runs(types=console.QA_TYPES, opener=fake, server_url="http://c/api")["items"]
    assert "workflowType%20IN%20%28qa%29" in fake.calls[-1][1]
    assert rows[0]["title"] == "QA of notes" and rows[0]["verdict"] == "QA_FINDINGS" and rows[0]["tested"] == "build-9"
    assert rows[0]["report"].startswith("QA_FINDINGS: 3 confirmed") and rows[0]["focus"] == "Look at the save path"
    console.list_swarm_runs(opener=fake, server_url="http://c/api")
    assert "workflowType%20IN%20%28swarm_coder%2Cswarm%29" in fake.calls[-1][1]  # the Build list asks for builds only
    monkeypatch.setattr(console, "list_swarm_runs", lambda **k: {"items": [{"types": k.get("types")}], "error": ""})
    assert json.loads(console.handle_get("/api/swarm-runs", {"area": ["qa"]}, bb)[2])["items"] == [{"types": ["qa"]}]
    assert json.loads(console.handle_get("/api/swarm-runs", {}, bb)[2])["items"] == [{"types": ["swarm_coder", "swarm"]}]


def test_the_qa_form_becomes_the_workflows_input_and_refuses_what_qa_would_not_run(monkeypatch, tmp_path):
    bb, _cid = _seed(monkeypatch, tmp_path)
    forms = {f["workflow"]: f for f in json.loads(console.handle_get("/api/launchers", {}, bb)[2])["launchers"]}
    fields = {f["name"]: f for f in forms["qa"]["fields"]}
    assert {"repoPath", "link", "targetUrl", "suites", "description", "maxRounds", "baselines", "ceilingUsd"} <= set(fields)
    assert (fields["suites"]["default"], fields["maxRounds"]["default"], fields["ceilingUsd"]["default"]) == ("auto", 3, 75)
    fake = _FakeConductor()
    launch = lambda values, **k: console.launch({"workflow": "qa", "values": values, **k}, author="human:a@b",  # noqa: E731
                                                opener=fake, server_url="http://c/api")
    assert "GitHub link or Folder" in launch({})["error"]
    assert "Unknown suite(s): fuzzing" in launch({"repoPath": str(tmp_path), "suites": "functional, fuzzing"})["error"]
    assert "http:// or https://" in launch({"repoPath": str(tmp_path), "targetUrl": "staging.example.com"})["error"]
    # Chaos breaks things on purpose: never against a deployed environment.
    assert "Chaos runs only against an app QA starts itself" in launch(
        {"repoPath": str(tmp_path), "suites": "chaos", "targetUrl": "https://staging.example.com"})["error"]
    assert fake.calls == []  # nothing reached Conductor
    out = launch({"repoPath": str(tmp_path), "suites": "functional,chaos", "maxRounds": 1, "description": "",
                  "targetUrl": "", "baselines": "compare", "ceilingUsd": 75})
    assert out["ok"] is True and out["workflow"] == "qa"
    method, url, payload = fake.calls[-1]
    assert (method, url) == ("POST", "http://c/api/workflow")
    # Only what the person changed is sent; the branch is a qa/ branch; no version anywhere.
    assert payload == {"name": "qa", "input": {"repoPath": str(tmp_path), "suites": "functional,chaos", "maxRounds": 1,
                                               "branchName": "qa/qa"}}
    definition = Path(__file__).resolve().parents[2] / "workers/workflows/qa.json"
    defaults = json.loads(definition.read_text())["inputTemplate"]
    assert fields["qaScope"]["default"] == defaults["qaScope"] == "changes"
    for scope in ("changes", "full"):
        assert launch({"repoPath": str(tmp_path), "qaScope": scope})["ok"]
        assert {**defaults, **fake.calls[-1][2]["input"]}["qaScope"] == scope
    out = launch({"repoPath": str(tmp_path), "description": "Look hard at the save path"})
    assert fake.calls[-1][2]["input"]["branchName"] == "qa/look-hard-at-save-path"


def test_run_qa_on_a_finished_build_tests_its_branch_and_links_the_two_runs(monkeypatch, tmp_path):
    bb, _cid = _seed(monkeypatch, tmp_path)
    from common import git
    repo = tmp_path / "repo"
    git.ensure_ready(str(repo))
    (repo / "app.txt").write_text("v1\n")
    git.git(str(repo), "add", "-A")
    git.git(str(repo), "commit", "-q", "-m", "app")
    git.git(str(repo), "switch", "-q", "-c", "swarm/notes-1a2b3c4d")   # the build's own work, not merged yet
    (repo / "notes.txt").write_text("notes\n")
    git.git(str(repo), "add", "-A")
    git.git(str(repo), "commit", "-q", "-m", "notes")
    git.git(str(repo), "switch", "-q", "-")
    build = {"workflowId": "build-9", "workflowName": "swarm", "workflowType": "swarm", "status": "COMPLETED",
             "input": {"repoPath": str(repo), "description": "Build notes"},
             "output": {"verdict": "DELIVERED", "sourceHandoff": {"branch": "swarm/notes-1a2b3c4d", "sourceRepoPath": str(repo),
                                                                   "repoPath": str(repo)}}}
    fake = _FakeConductor(runs={"build-9": build, "q1": _qa_row("q1", tested="build-9")})
    out = console.launch({"workflow": "qa", "values": {"repoPath": str(repo)}, "continueFrom": "build-9"},
                         author="human:a@b", opener=fake, server_url="http://c/api")
    assert out["ok"] is True
    start = fake.calls[-1][2]
    assert start["correlationId"] == "qa:build-9"  # how each page finds the other
    assert "/.cc-worktrees/continue-" in start["input"]["repoPath"]  # not merged yet: a checkout of the run's branch
    # QA tests that branch as it is: no "follow-up" request. It names the build, so its agents are handed what that
    # build changed and where it ended (common/context_pack.py since_part).
    assert "description" not in start["input"] and start["input"]["continueFrom"] == "build-9"
    chain = console.chain_of("build-9", opener=fake, server_url="http://c/api")
    assert chain["id"] == "build-9" and [c["id"] for c in chain["children"]] == ["q1"]


def test_a_qa_runs_page_is_built_around_its_report(monkeypatch, tmp_path):
    bb, _cid = _seed(monkeypatch, tmp_path)
    from common import blackboard
    blackboard.post_fact("q1", "harness", "qa_plan", {
        "summary": "a notes service", "suitesRun": ["functional", "chaos"], "target": "",
        "suitesNotRun": [{"suite": "visual", "why": "not asked for"}],
        "risks": [{"id": "flush", "class": "partial-failure", "risk": "high", "hypothesis": "acknowledged before written"}],
        "charters": [{"id": "suite-functional", "title": "Functional suite", "risk": "low", "from": "suite"}]})
    assert console.qa_view("q1", blackboard_dir=bb) == {
        "planned": True, "rounds": 0, "report": {},
        "plan": {"summary": "a notes service", "app": None, "suitesRun": ["functional", "chaos"], "target": "",
                 "suitesNotRun": [{"suite": "visual", "why": "not asked for"}], "kept": None, "notes": None,
                 "risks": [{"id": "flush", "class": "partial-failure", "risk": "high", "hypothesis": "acknowledged before written"}],
                 "charters": [{"id": "suite-functional", "title": "Functional suite", "risk": "low", "from": "suite"}]}}
    report = {"verdict": "QA_FINDINGS", "counts": {"confirmed": 1, "passed": 4}, "findings": [{"id": "risk-flush/kill", "status": "confirmed"}]}
    blackboard.post_fact("q1", "harness", "qa_round", {"round": 1, "results": [], "next": [], "report": report})
    fake = _FakeConductor(runs={"q1": {**_qa_row("q1", status="RUNNING"), "workflowName": "qa", "tasks": [
        {"referenceTaskName": "measure__1", "status": "IN_PROGRESS", "taskType": "qa_measure"}]}})
    monkeypatch.setenv("CONDUCTOR_SERVER_URL", "http://c/api")
    view = console.run_view("q1", blackboard_dir=bb, opener=fake, server_url="http://c/api")
    assert view["qa"]["report"] == {**report, "suiteCounts": {}} and view["qa"]["rounds"] == 1 and view["chain"] is None
    assert view["run"]["title"] == "QA of notes"
    assert view["snapshot"]["phase"].startswith("measuring round 1: the harness is running every test itself")
    # A build run's view has no QA report, and its chain names the QA runs that tested it.
    build = console.run_view("build-9", blackboard_dir=bb, opener=_FakeConductor(runs={
        "build-9": {"workflowId": "build-9", "workflowName": "swarm", "workflowType": "swarm", "status": "COMPLETED", "input": {}, "output": {}},
        "q1": _qa_row("q1", tested="build-9")}), server_url="http://c/api")
    assert build["qa"] is None and [(c["id"], c["step"]) for c in build["chain"]["children"]] == [("q1", "QA")]


def _chain_row(wid, kind, came_from="", *, link="continue", status="COMPLETED", verdict="DELIVERED", parent="",
               start="2026-11-21T10:00:00Z"):
    return {"workflowId": wid, "workflowType": kind, "status": status, "startTime": start, "parentWorkflowId": parent,
            "correlationId": f"{link}:{came_from}" if came_from else "", "input": {}, "output": {"verdict": verdict}}


def test_a_runs_chain_runs_from_the_product_through_its_builds_and_their_qa_runs():
    rows = [_chain_row("p1", "product"),
            _chain_row("b1", "swarm", "p1", start="2026-11-21T11:00:00Z"),
            _chain_row("item-of-b1", "swarm_item", "p1", parent="b1"),  # a run's own child carries its correlation id
            _chain_row("q1", "qa", "b1", link="qa", verdict="QA_FINDINGS"),
            _chain_row("f1", "swarm", "q1"),
            _chain_row("b2", "swarm", "p1", status="RUNNING", verdict="", start="2026-11-21T12:00:00Z"),
            _chain_row("alone", "swarm")]
    chain = console.run_chain("q1", rows)
    flat = lambda n, d=0: [(d, n["id"], n["link"], n["current"]), *[x for c in n["children"] for x in flat(c, d + 1)]]
    assert flat(chain) == [(0, "p1", "", False), (1, "b1", "continue", False), (2, "q1", "qa", True),
                           (3, "f1", "continue", False), (1, "b2", "continue", False)]
    # What each still waits on: the fix is delivered and nobody has tested it; the hand-over has been built.
    waits = lambda n: [(n["id"], n["notBuilt"], n["notTested"]), *[x for c in n["children"] for x in waits(c)]]
    assert waits(chain) == [("p1", False, False), ("b1", False, False), ("q1", False, False),
                            ("f1", False, True), ("b2", False, False)]
    assert console.run_chain("alone", rows) is None and console.run_chain("item-of-b1", rows) is None
    # A product run nobody built is waiting on a build.
    assert console.run_chain("p2", [_chain_row("p2", "product"), _chain_row("q9", "qa", "p2", link="qa")])["notBuilt"]


def test_each_run_in_a_chain_is_named_by_its_step_not_by_the_preamble_every_follow_up_shares():
    build = ("Build what the product team handed over in `product/`. Read it.\n\nBuild step 2 of its roadmap "
        "(`product/roadmap.md`) now:\n\n## 2. Search contacts (medium)\n\nBuild search.")
    assert console.chain_step("swarm", "product", {"description": build}) == ("Build", "Step 2: Search contacts")
    # A next step started on a build is a follow-up whose request is the step: it is still that step's build.
    follow = "Follow-up to an earlier swarm run (\"x\"). Build on it.\n\n" + build
    assert console.chain_step("swarm", "swarm", {"description": follow}) == ("Build", "Step 2: Search contacts")
    from common import qa
    fix = f"{qa.FIX_REQUEST} (QA run q1): 5 defect(s), shown by 7 failing test(s). More."
    assert console.chain_step("swarm", "qa", {"description": fix}) == ("Fix", "5 defects from QA")
    assert console.chain_step("swarm", "swarm", {"description": "Follow-up to an earlier swarm run (\"x\").\n\nadd sqlite"}) \
        == ("Follow-up", "add sqlite")
    assert console.chain_step("qa", "swarm", {"description": "Look at the save path"}) == ("QA", "")
    assert console.chain_step("product", "product", {"description": "Continue the product work..."}) == ("Product", "taken further")


def test_a_deploy_joins_the_chain_under_the_run_it_shipped_and_its_fix_under_it():
    rows = [_chain_row("b1", "swarm"),
            _chain_row("q1", "qa", "b1", link="qa", verdict="QA_PASSED"),
            _chain_row("d1", "deploy", "q1", link="deploy", verdict="NOT_DEPLOYED"),
            _chain_row("qa-of-d1", "qa", "q1", link="deploy", parent="d1"),  # the deploy's own QA child: not a chain node
            _chain_row("f1", "swarm", "d1")]
    chain = console.run_chain("d1", rows)
    flat = lambda n, d=0: [(d, n["id"], n["link"]), *[x for c in n["children"] for x in flat(c, d + 1)]]
    assert flat(chain) == [(0, "b1", ""), (1, "q1", "qa"), (2, "d1", "deploy"), (3, "f1", "continue")]
    from common import deploy
    assert console.chain_step("deploy", "qa", {"description": "Deploy this code."}) == ("Deploy", "")
    fix = deploy.fix_request({"verdict": "NOT_DEPLOYED", "why": "staging is not healthy"}, "d1")
    assert console.chain_step("swarm", "deploy", {"description": fix}) == ("Fix", "what stopped the deploy")


def test_a_deploy_takes_its_cloud_from_the_form_or_else_from_the_console_s_settings(monkeypatch):
    monkeypatch.delenv("DEPLOY_GCP_PROJECT", raising=False)
    monkeypatch.delenv("DEPLOY_GCP_REGION", raising=False)
    values, problem = console._deploy_settings({"repoPath": "/x"})
    assert "DEPLOY_GCP_PROJECT" in problem
    monkeypatch.setenv("DEPLOY_GCP_PROJECT", "proj-1")
    monkeypatch.setenv("DEPLOY_GCP_REGION", "us-central1")
    values, problem = console._deploy_settings({"repoPath": "/x", "gcpRegion": "europe-west1"})
    assert problem == "" and values["gcpProject"] == "proj-1" and values["gcpRegion"] == "europe-west1"


# ───────────────────── the files one item's task changed ──────────────────────
def test_an_items_drawer_lists_the_files_its_task_created_updated_and_deleted(monkeypatch, tmp_path):
    """Each session records what it did to the tree (created, updated, deleted); the item's reports carry it,
    and the item's page folds its attempts into the item's net effect."""
    bb, _cid = _seed(monkeypatch, tmp_path)
    from common import blackboard
    import board_trace
    run = "run-files"
    post = lambda **d: blackboard.post_fact(run, "harness", "swarm_report", {"round": 1, **d})  # noqa: E731
    # Attempt 1 of the item: its agent created two files, edited one, and its reviewer fixed one.
    post(item="web-css", attempt=1, files=["web/theme.css", "web/app.css", "web/tmp.css"],
         changes=[{"path": "web/theme.css", "status": "A"}, {"path": "web/tmp.css", "status": "A"}, {"path": "web/app.css", "status": "M"},
                  {"path": "api/server.js", "status": "M"}],          # a teammate's file, edited while this session ran
         reviewFixed=["web/index.html"], reviewChanges=[{"path": "web/index.html", "status": "M"}])
    # Attempt 2 (a rework): it removed the scratch file it had made, deleted an old stylesheet, edited its theme again.
    post(item="web-css", attempt=2, files=["web/theme.css"],
         changes=[{"path": "web/tmp.css", "status": "D"}, {"path": "web/legacy.css", "status": "D"}, {"path": "web/theme.css", "status": "M"}],
         reviewChanges=[])
    post(item="api", attempt=1, files=["api/server.js"], changes=[{"path": "api/server.js", "status": "M"}], reviewChanges=[])
    got = board_trace.item_files(run, "web-css")
    assert got["source"] == "sessions" and got["reported"] is True
    assert got["files"] == [
        {"path": "web/theme.css", "status": "created", "by": "its agent"},        # created, then edited: still created by it
        {"path": "web/app.css", "status": "updated", "by": "its agent"},
        {"path": "web/index.html", "status": "updated", "by": "its reviewer"},
        {"path": "web/legacy.css", "status": "deleted", "by": "its agent"}]
    # Made and removed by the same item: no net change. A teammate's file is left to the teammate.
    assert [f["path"] for f in board_trace.item_files(run, "api")["files"]] == ["api/server.js"]
    # An item that has not reported yet, and one that changed nothing.
    assert board_trace.item_files(run, "not-started") == {"files": [], "source": "reports", "reported": False}
    status, _ctype, body = console.handle_get("/api/trace", {"run": [run], "item": ["web-css"]}, bb)
    assert status == 200 and [f["status"] for f in json.loads(body)["files"]["files"]] == ["created", "updated", "updated", "deleted"]


def test_a_run_from_before_sessions_recorded_changes_shows_the_agents_own_list(monkeypatch, tmp_path):
    bb, _cid = _seed(monkeypatch, tmp_path)
    from common import blackboard
    import board_trace
    blackboard.post_fact("old-run", "harness", "swarm_report", {"round": 1, "item": "web-material-css", "attempt": 1,
                                                                "files": ["web/material.css", "web/index.html"], "reviewFixed": ["web/app.js"]})
    plain = board_trace.item_files("old-run", "web-material-css")
    assert plain["source"] == "reports" and {f["status"] for f in plain["files"]} == {"updated"}
    # With the run's own diff beside it, each file is marked with what the run did to it.
    marked = board_trace.item_files("old-run", "web-material-css", {"web/material.css": "A", "web/index.html": "M"})
    assert marked["files"] == [{"path": "web/material.css", "status": "created", "by": "its agent"},
                               {"path": "web/app.js", "status": "updated", "by": "its reviewer"},
                               {"path": "web/index.html", "status": "updated", "by": "its agent"}]


def test_a_qa_report_exports_as_csv_and_counts_by_suite(tmp_path, monkeypatch):
    """The report's defects and failing tests leave the console as CSV, and each suite's card has its counts: for
    a report written before it carried them, the same count from the same results."""
    from common import blackboard as bb
    board = str(tmp_path / "board")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", board)
    run = "qa-export-1"
    bb.post_fact(run, "harness", "qa_plan", {"suitesRun": ["functional"]})
    results = [{"id": "f/a", "suite": "functional", "status": "passed"}, {"id": "f/b", "suite": "functional", "status": "confirmed"}]
    report = {"verdict": "QA_FINDINGS", "findings": [{**results[1], "requirement": "R4", "command": "node b.mjs"}],
              "defects": [{"title": "lost update", "severity": "high", "cause": "server.js:105", "tests": ["f/b"]}]}
    bb.post_fact(run, "harness", "qa_round", {"round": 1, "results": results, "report": report})
    view = console.qa_view(run, blackboard_dir=board)
    assert view["report"]["suiteCounts"]["functional"] == {"tests": 2, "passed": 1, "failing": 1, "disputed": 0, "unrunnable": 0, "defects": 1}
    status, ctype, body = console.handle_get("/api/qa/export", {"run": [run], "what": ["defects"]}, board)
    assert status == 200 and ctype.startswith("text/csv") and b"lost update" in body and b"server.js:105" in body
    status, ctype, body = console.handle_get("/api/qa/export", {"run": [run], "what": ["findings"]}, board)
    assert status == 200 and body.decode().splitlines()[1].startswith("f/b,confirmed,functional")
    assert console.handle_get("/api/qa/export", {"run": [run], "what": ["everything"]}, board)[0] == 400
    page = open(Path(console.__file__).parent / "console.html").read()
    assert "/api/qa/export?run=" in page and "suiteCounts" in page


def test_a_stopped_runs_spend_is_read_from_its_board(tmp_path, monkeypatch):
    """A stopped run has no output to carry its spend: the list showed $0 for a QA run stopped at $26.72."""
    from common import blackboard as bb, budget_gate
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    bb.post_fact("stopped-run", "agent:x", budget_gate.SPEND_KIND, {"usd": 26.72, "author": "agent:x"})
    row = console._run_row({"workflowId": "stopped-run", "workflowType": "qa", "status": "TERMINATED",
                            "input": {"repoPath": "/x/cse", "ceilingUsd": 150}, "output": {}})
    assert row["spendUsd"] == 26.72 and row["status"] == "TERMINATED"


def test_a_build_run_started_on_a_qa_run_fixes_what_it_found(tmp_path, monkeypatch):
    """From a QA report to a fix: the request is the report's defects, the code is the QA branch (the tested code
    and QA's tests), and nothing of a build is resumed."""
    from common import blackboard as bb
    board = str(tmp_path / "board")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", board)
    run = "qa-fix-1"
    finding = {"id": "f/b", "suite": "functional", "status": "confirmed", "requirement": "R4", "command": "node .cc/qa/tests/f/b.mjs",
               "rootCause": {"file": "server.js", "line": 105, "why": "stale lookup"}}
    bb.post_fact(run, "harness", "qa_plan", {"suitesRun": ["functional"]})
    bb.post_fact(run, "harness", "qa_round", {"round": 1, "results": [finding], "report": {
        "verdict": "QA_FINDINGS", "findings": [finding], "defects": [{"title": "lost update", "severity": "high", "cause": "server.js:105", "tests": ["f/b"]}]}})
    status, _ctype, body = console.handle_get("/api/qa/fix-request", {"run": [run]}, board)
    asked = json.loads(body)
    assert status == 200 and asked["defects"] == 1 and asked["tests"] == 1 and "1. [high] lost update" in asked["description"]
    prior = {"workflowName": "qa", "status": "COMPLETED", "output": {"sourceHandoff": {"branch": "qa/x", "sourceRepoPath": "/repo"}}}
    monkeypatch.setattr(console, "_get_run", lambda *a, **k: prior)
    from common import git
    monkeypatch.setattr(git, "continuation_checkout", lambda repo, branch: f"{repo}/.cc-worktrees/{branch}")
    # Started with no text of its own: the request is the report. With the person's edited text: theirs.
    values = console.prepare_continuation(run, {"description": ""}, "swarm")
    assert values["repair"] is True
    assert values["repoPath"] == "/repo/.cc-worktrees/qa/x" and values["description"] == asked["description"]
    # It names the QA run (its agents are handed where QA ended); swarm_setup resumes only a build, so it plans.
    assert values["continueFrom"] == run
    assert console.prepare_continuation(run, {"description": "Fix only the lost update."}, "swarm")["description"] == "Fix only the lost update."
    page = (Path(console.__file__).parent / "console.html").read_text()
    assert "fixFindings()" in page and "/api/qa/fix-request?run=" in page and "Fix what QA found" in page


def test_each_board_item_carries_how_long_it_has_taken(tmp_path, monkeypatch):
    """The time with its agent and with its reviewer, from the board's own record; waiting is not counted."""
    from common import blackboard as bb
    import board as board_mod
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    run = "timed-run"
    clock = iter([1000.0, 1300.0, 1420.0, 2000.0, 2600.0])
    with monkeypatch.context() as clock_patch:
        clock_patch.setattr(bb.time, "time", lambda: 0.0)
        for item, state in (("a", "in_progress"), ("a", "review"), ("a", "done"), ("b", "in_progress"), ("c", "backlog")):
            bb.post_fact(run, "harness", "state", {"item": item, "state": state})
    facts = sorted(bb.read_facts(run, kind="state"), key=lambda f: (f["data"]["item"], ["in_progress", "review", "done", "backlog"].index(f["data"]["state"])))
    monkeypatch.setattr(bb, "read_facts", lambda cid, kind=None, **k: [{**f, "ts": ts} for f, ts in zip(facts, clock)])
    times = board_mod.item_times(run, now=2900.0)
    assert times["a"] == {"workSeconds": 300, "reviewSeconds": 120, "running": False, "seconds": 420}
    assert times["b"] == {"workSeconds": 900, "reviewSeconds": 0, "running": True, "seconds": 900}   # still with its agent
    assert "c" not in times                                                                            # never started
    page = (Path(console.__file__).parent / "console.html").read_text()
    assert "cardTime(it)" in page and "so far" in page


def test_the_status_line_says_how_far_the_harness_is_while_it_runs_the_tests():
    """Eighty runs take minutes, and the page read the same sentence throughout ("seems stuck"). Each run is a task of
    its own (workers/swarm/qa_runs.py): how far along is read off this round's run tasks, a chain counted as one."""
    import swarm_state
    runs = [{"referenceTaskName": f"test_r1_j{n}_c_t{n}_0__1", "taskType": "qa_test_run", "status": "COMPLETED",
             "outputData": {"exitCode": 1 if n < 2 else 0}} for n in range(3)]
    runs += [{"referenceTaskName": "test_r1_chain__1", "taskType": "SUB_WORKFLOW", "status": "IN_PROGRESS"},
             {"referenceTaskName": "test_r0_j0_old__0", "taskType": "qa_test_run", "status": "COMPLETED", "outputData": {"exitCode": 1}}]
    wf = {"workflowName": "qa", "status": "RUNNING", "tasks": [
        {"referenceTaskName": "measure_runs_join__1", "status": "IN_PROGRESS"}, *runs]}
    assert swarm_state._phase(wf, {"items": [{"id": "a"}]}).endswith("3 of 4 run tasks done, 2 failing so far")
    wf["tasks"] = wf["tasks"][:1]
    assert swarm_state._phase(wf, {"items": [{"id": "a"}]}).endswith("on fresh copies of the code")


def test_a_run_started_on_earlier_work_designs_nothing_it_was_not_asked_to(tmp_path, monkeypatch):
    """Two fix runs each formed a three-architect team and wrote a TLA+ model before the first fix: 30 and 38
    minutes. A fix run has no spec, no design documents and no design team; a follow-up on a build has no team.
    What the person sets explicitly stands."""
    from common import blackboard as bb, git
    board = str(tmp_path / "board")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", board)
    finding = {"id": "f/b", "suite": "functional", "status": "confirmed", "requirement": "R4", "command": "node .cc/qa/tests/f/b.mjs"}
    bb.post_fact("qa-1", "harness", "qa_plan", {"suitesRun": ["functional"]})
    bb.post_fact("qa-1", "harness", "qa_round", {"round": 1, "results": [finding], "report": {
        "verdict": "QA_FINDINGS", "findings": [finding], "defects": [{"title": "lost update", "severity": "high", "tests": ["f/b"]}]}})
    monkeypatch.setattr(git, "continuation_checkout", lambda repo, branch: f"{repo}/.cc-worktrees/{branch}")
    handoff = {"sourceHandoff": {"branch": "b", "sourceRepoPath": "/repo"}}
    monkeypatch.setattr(console, "_get_run", lambda *a, **k: {"workflowName": "qa", "status": "COMPLETED", "output": handoff})
    fix = console.prepare_continuation("qa-1", {"description": "", "specs": "auto"}, "swarm")
    assert (fix["specs"], fix["design"], fix["architects"], fix["verifiers"]) == ("none", "none", "1", "0")
    assert "THIS IS A FIX RUN, NOT A NEW SYSTEM" in fix["description"] and "QA's failing tests ARE the checks" in fix["description"]
    asked = console.prepare_continuation("qa-1", {"description": "", "specs": "tla", "architects": "3"}, "swarm")
    assert (asked["specs"], asked["architects"]) == ("tla", "3")
    monkeypatch.setattr(console, "_get_run", lambda *a, **k: {"workflowName": "swarm", "status": "COMPLETED", "input": {}, "output": handoff})
    more = console.prepare_continuation("build-1", {"description": "add docs"}, "swarm")
    assert more["architects"] == "1" and "specs" not in more and more["continueFrom"] == "build-1"


def test_a_run_that_was_not_delivered_says_why():
    """Every incomplete run had to be investigated by hand: the page said INCOMPLETE and nothing else."""
    wf = {"status": "COMPLETED", "input": {"ceilingUsd": 60, "maxRounds": 8}, "output": {"verdict": "INCOMPLETE", "spendUsd": 60.29},
          "tasks": [{"referenceTaskName": "remeasure__1", "outputData": {"results": [
                        {"id": "api", "exitCode": 1, "output": "FAIL: expected HTTP 200, got 401: UNAUTHENTICATED\n"},
                        {"id": "ui", "exitCode": 0, "output": "ok"}]}},
                    {"referenceTaskName": "decide__1", "outputData": {"overBudget": True, "spentUsd": 60.29,
                                                                    "assessment": "startup and login block the API checks"}}]}
    why = console.why_not_delivered(wf)
    assert why["ended"] == "it spent its ceiling ($60.29 of $60) with work still to do"
    assert why["red"] == [{"id": "api", "said": "FAIL: expected HTTP 200, got 401: UNAUTHENTICATED"}] and (why["green"], why["checks"]) == (1, 2)
    assert why["lead"] == "startup and login block the API checks"
    wf["tasks"][1]["outputData"] = {"idle": True, "assessment": "nothing more"}
    assert "nothing more to do while checks were still red" in console.why_not_delivered(wf)["ended"]
    assert console.why_not_delivered({**wf, "output": {"verdict": "DELIVERED"}}) is None
    page = (Path(console.__file__).parent / "console.html").read_text()
    assert "whyNotPanel(v.whyNot)" in page and "Why it is not delivered" in page


def test_a_running_measurement_says_how_far_it_is_and_that_failed_checks_run_again_alone():
    """Run R034: the page said "running the checks" for ten minutes while eleven failed checks ran again, one by one."""
    import swarm_state
    checks = [{"id": "a", "status": "passed", "seconds": 3}, {"id": "b", "status": "failed", "exitCode": 1, "tail": "boom"},
              {"id": "c", "status": "running", "seconds": 34.2, "alone": True}, {"id": "d", "status": "waiting"}]
    wf = {"workflowName": "swarm", "status": "RUNNING", "tasks": [
        {"referenceTaskName": "measure__1", "status": "IN_PROGRESS", "outputData": {"checks": checks, "pass": "again alone"}}]}
    m = swarm_state.measuring(wf)
    assert m["round"] == 1 and m["running"] and len(m["checks"]) == 4
    words = swarm_state.measure_words(wf)
    assert words.startswith("2 of 4 checks done (1 passed, 1 failed)") and "again, alone" in words and "c (34 s)" in words
    done = {"workflowName": "swarm", "status": "RUNNING", "tasks": [
        {"referenceTaskName": "measure__2", "status": "COMPLETED", "outputData": {"results": [
            {"id": "a", "command": "x", "exitCode": 0, "seconds": 1.0}, {"id": "b", "command": "y", "exitCode": 1, "output": "red"}]}}]}
    last = swarm_state.measuring(done)
    assert last["round"] == 2 and not last["running"] and [c["status"] for c in last["checks"]] == ["passed", "failed"]
    assert last["checks"][1]["tail"] == "red"


def test_the_deploy_area_lists_each_service_once_with_what_is_live_on_it(monkeypatch, tmp_path):
    """A stopped deploy reports no output: its row must still group under its service (deploy run R054 was listed
    as a second service in "null / null")."""
    rows = [{"id": "d3", "status": "RUNNING", "verdict": "", "service": "minecraft", "project": "p", "region": "r",
             "startTime": "3", "repo": "/x/minecraft"},
            {"id": "d2", "status": "COMPLETED", "verdict": "DEPLOYED", "service": "minecraft", "project": "p", "region": "r",
             "release": 2, "startTime": "2", "repo": "/x/minecraft"},
            {"id": "d1", "status": "TERMINATED", "verdict": "", "service": console._set("null"), "project": "p", "region": "r",
             "startTime": "1", "repo": "/x/minecraft"}]
    monkeypatch.setattr(console, "list_swarm_runs", lambda *a, **k: {"items": rows, "error": ""})
    got = console.deploy_services(blackboard_dir=str(tmp_path))["services"]
    assert len(got) == 1 and got[0]["service"] == "minecraft" and got[0]["deploys"] == 3
    assert got[0]["live"]["id"] == "d2" and got[0]["running"]["id"] == "d3" and not got[0]["tornDown"]


class _TeardownCloud:
    def __init__(self, *, sql_refuses=False):
        self.calls, self.sql_refuses = [], sql_refuses

    def stop_proxy(self, svc):
        self.calls.append(("stop_proxy", svc))

    def delete_service(self, svc):
        self.calls.append(("delete_service", svc))
        return True

    def delete_job(self, job):
        self.calls.append(("delete_job", job))

    def delete_worker_pool(self, pool):
        self.calls.append(("delete_worker_pool", pool))
        return True

    def delete_instance(self):
        from common import cloud_run
        self.calls.append(("delete_instance",))
        if self.sql_refuses:
            raise cloud_run.CloudError("api", "gcloud sql instances delete", "Cloud SQL Admin API has not been used")
        return True


def _teardown_setup(monkeypatch, tmp_path, cloud, database, **release):
    from common import deploy
    n = deploy.names({"project": "p", "region": "r"}, "minecraft")
    monkeypatch.setattr(console, "_deploy_cloud", lambda run, **k: (cloud, n, ""))
    monkeypatch.setattr(console, "_get_run", lambda run, **k: {"tasks": [
        {"referenceTaskName": "build__1", "outputData": {"release": {"database": database, **release}}}]})
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path))
    from common import cloud_run
    monkeypatch.setattr(cloud_run, "_run_status", lambda run: "COMPLETED")


def test_a_teardown_never_touches_a_database_the_app_does_not_have(monkeypatch, tmp_path):
    """Deploy run R119: its service was deleted, then a database delete it never needed was refused."""
    _seed(monkeypatch, tmp_path)
    cloud = _TeardownCloud()
    _teardown_setup(monkeypatch, tmp_path, cloud, "none")
    refused = console.deploy_teardown("d1", {"confirm": "minecraft", "deleteDatabase": True, "confirmDatabase": "minecraft-db"},
                                      author="human:a")
    assert not refused["ok"] and "no database" in refused["error"] and cloud.calls == []
    done = console.deploy_teardown("d1", {"confirm": "minecraft"}, author="human:a")
    assert done["ok"] and done["gone"] and ("delete_service", "minecraft") in cloud.calls
    assert not any(c[0] in ("delete_job", "delete_instance") for c in cloud.calls)


def test_what_a_teardown_did_is_recorded_even_when_a_later_step_is_refused(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)
    cloud = _TeardownCloud(sql_refuses=True)
    _teardown_setup(monkeypatch, tmp_path, cloud, "postgres")
    got = console.deploy_teardown("d2", {"confirm": "minecraft", "deleteDatabase": True, "confirmDatabase": "minecraft-db"},
                                  author="human:a")
    assert not got["ok"] and got["gone"] and got["done"] == ["deleted the service minecraft"]
    from common import blackboard as bb
    fact = [f["data"] for f in bb.read_facts("d2", kind="deploy_step")][-1]
    assert fact["step"] == "teardown" and fact["gone"] is True and "then stopped" in fact["text"]


def test_a_deploy_whose_settle_was_completed_by_hand_still_shows_its_release_live(monkeypatch, tmp_path):
    """Deploy run R220: its settle step was completed in the Conductor UI with no verdict; the services list then
    took an older, torn-down deploy as the live one and said "Torn down"."""
    from common import blackboard as bb
    _seed(monkeypatch, tmp_path)
    bb.post_fact("d2", "harness:deploy", "deploy_step", {"step": "release", "text": "r1", "revision": "minecraft-r1-b", "release": 1})
    bb.post_fact("d1", "x", "deploy_step", {"step": "teardown", "gone": True, "text": "deleted"})
    rows = [{"id": "d2", "status": "COMPLETED", "verdict": "null", "service": "minecraft", "project": "p", "region": "r", "startTime": "2"},
            {"id": "d1", "status": "COMPLETED", "verdict": "DEPLOYED", "service": "minecraft", "project": "p", "region": "r", "startTime": "1"}]
    monkeypatch.setattr(console, "list_swarm_runs", lambda *a, **k: {"items": rows, "error": ""})
    s = console.deploy_services()["services"][0]
    assert s["live"]["id"] == "d2" and s["live"]["revision"] == "minecraft-r1-b" and s["live"]["unsettled"] and not s["tornDown"]


def test_two_builds_of_the_same_roadmap_step_are_competing_lines_whatever_their_layout(monkeypatch):
    """sample CRM: face0072 and R027 both built step 1 from one product run, in different layouts (9% of files
    shared); R164 continued R027 with step 2."""
    step = lambda n, t: ("Build what the product team handed over in `product/`. Read it.\n\nBuild step %s of its roadmap "
                         "(`product/roadmap.md`) now:\n\n## %s. %s (large)\n" % (n, n, t))
    inputs = {"a1": step(1, "Work the exact promise"), "b1": step(1, "Work the exact promise"),
              "b2": "Follow-up to an earlier swarm run (\"x\").\n\n" + step(2, "Create one relationship safely"),
              "c1": step(1, "Something else entirely")}
    monkeypatch.setattr(console, "_input_of", lambda run, **k: {"description": inputs.get(run, "")})
    by_id = {"a1": {"id": "a1", "workflow": "swarm"}, "b1": {"id": "b1", "workflow": "swarm"},
             "b2": {"id": "b2", "workflow": "swarm", "continues": "b1"}, "c1": {"id": "c1", "workflow": "swarm"}}
    steps, origin = console._lineage_steps("b2", by_id)
    assert origin == "b1" and steps == {("1", "work the exact promise"), ("2", "create one relationship safely")}
    assert console._lineage_steps("a1", by_id)[0] & steps
    # Two product runs may number different steps alike: the title must match too.
    assert not console._lineage_steps("c1", by_id)[0] & console._lineage_steps("a1", by_id)[0]


def test_a_second_build_of_a_built_step_is_refused_unless_asked_for(monkeypatch, tmp_path):
    monkeypatch.setattr(console, "step_builds", lambda repo, key, **k: [
        {"run": "face0072-x", "status": "COMPLETED", "verdict": "DELIVERED", "branch": "swarm/a-face0072", "merged": False,
         "repo": str(tmp_path)}] if key == ("1", "work the exact promise") else [])
    started = []
    monkeypatch.setattr(console, "_conductor", lambda *a, **k: (started.append(a) or (200, "new-run")))
    monkeypatch.setattr(console, "_record_start", lambda *a, **k: None)
    request = ("Build what the product team handed over in `product/`.\n\nBuild step 1 of its roadmap (`product/roadmap.md`) "
               "now:\n\n## 1. Work the exact promise (large)\n")
    refused = console.launch({"workflow": "swarm", "values": {"repoPath": str(tmp_path), "description": request}}, author="a")
    assert not refused["ok"] and refused["duplicate"][0]["run"] == "face0072-x" and "buildAgain" in refused["error"]
    assert "swarm/a-face0072" in refused["error"] and "not merged" in refused["error"] and started == []
    again = console.launch({"workflow": "swarm", "buildAgain": True, "values": {"repoPath": str(tmp_path), "description": request}},
                           author="a")
    assert again["ok"] and started


def test_a_follow_up_reaches_the_workflow_with_the_run_it_continues(monkeypatch, tmp_path):
    """Repair run R203 started with continueFrom '': build_payload keeps only form fields."""
    sent = []
    monkeypatch.setattr(console, "_conductor", lambda method, path, body=None, **k: (sent.append(body) or (200, "new-run")))
    monkeypatch.setattr(console, "_record_start", lambda *a, **k: None)
    monkeypatch.setattr(console, "prepare_continuation", lambda prior, values, name, **k: {**values, "continueFrom": prior,
                                                                                          "repoPath": str(tmp_path)})
    monkeypatch.setattr(console, "step_builds", lambda *a, **k: [])
    got = console.launch({"workflow": "swarm", "continueFrom": "prior-run",
                          "values": {"repoPath": str(tmp_path), "description": "add search"}}, author="a")
    assert got["ok"] and sent[-1]["input"]["continueFrom"] == "prior-run"
    assert sent[-1]["correlationId"] == "continue:prior-run"


def test_building_every_roadmap_step_starts_the_next_once_and_stops_at_a_step_not_delivered(monkeypatch, tmp_path):
    """"Build every remaining step": each delivered step starts the next on its branch, as "Build step N" does."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    runs = {"b1": {"workflowName": "swarm", "status": "COMPLETED", "output": {"verdict": "DELIVERED"},
                   "input": {"ceilingUsd": 30, "specs": "none", "description": "step 1", "repoPath": "/x"}},
            "b2": {"workflowName": "swarm", "status": "COMPLETED", "output": {"verdict": "INCOMPLETE"}, "input": {}}}
    monkeypatch.setattr(console, "_conductor", lambda m, p, body=None, **k: (200, {"results": [{"workflowId": r} for r in runs]}))
    monkeypatch.setattr(console, "_get_run", lambda run, tasks=False, **k: runs[run])
    children = {"b1": [], "b2": []}
    monkeypatch.setattr(console, "chain_of", lambda run, **k: {"id": "p", "workflow": "product", "current": False, "children": [
        {"id": run, "workflow": "swarm", "current": True, "children": children[run]}]})
    monkeypatch.setattr(console, "next_roadmap_step", lambda run, chain, **k: {"step": 2, "of": 5, "request": "Build step 2"})
    started = []
    monkeypatch.setattr(console, "launch", lambda payload, author, **k: (started.append((payload, author)) or
                                                                        {"ok": True, "run": "b1-next"}))
    console._record_start("b1", "human:a@b.c", allSteps=True)
    console._record_start("b2", "human:a@b.c", allSteps=True)
    acted = console.advance_all_steps()
    assert started == [({"workflow": "swarm_coder", "continueFrom": "b1", "allSteps": True,
                         "values": {"ceilingUsd": 30, "specs": "none", "description": "Build step 2"}}, "human:a@b.c")]
    assert {"run": "b2", "stopped": "step not delivered (incomplete): the chain stops here"} in acted
    children["b1"] = [{"id": "b1-next", "workflow": "swarm", "current": False, "children": []}]  # now continued
    assert console.advance_all_steps() == [] and len(started) == 1  # never twice; b2 stays stopped


def _review_run(status="RUNNING", gate=True):
    comments = [{"path": "a.py", "line": 3, "body": "A retry charges twice.", "severity": "blocking"},
                {"path": "b.py", "line": 9, "body": "The error is swallowed.", "severity": "blocking"}]
    return {"workflowId": "rev-1", "workflowName": "pr_review", "workflowType": "pr_review", "status": status,
            "startTime": 1, "input": {"repo": "acme/app", "prNumber": 7, "reviewGuidance": "the retry path"},
            "variables": {"currentReview": {"summary": "Changes requested.", "verdict": "request_changes",
                                            "comments": comments}},
            "output": {}, "tasks": [{"taskType": "WAIT", "referenceTaskName": "review_gate__1", "taskId": "t-9",
                                     "status": "IN_PROGRESS" if gate else "COMPLETED",
                                     "inputData": {"availableActions": ["approve", "investigate", "revise", "stop",
                                                                        "later"]}}]}


def test_a_review_starts_from_a_pull_request_link_with_its_gate_on(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)
    fake = _FakeConductor()
    out = console.launch({"workflow": "pr_review", "values": {"link": "https://github.com/acme/app/pull/7",
                                                              "reviewGuidance": "the retry path"}},
                         author="human:a@b", opener=fake, server_url="http://c/api")
    assert out["ok"] is True
    started = fake.calls[-1][2]
    assert started["name"] == "pr_review" and "link" not in started["input"]
    assert {k: started["input"][k] for k in ("repo", "prNumber", "approve", "reviewGuidance")} == {
        "repo": "acme/app", "prNumber": 7, "approve": True, "reviewGuidance": "the retry path"}
    # A link that names no pull request is refused with the reason, and nothing starts.
    fake = _FakeConductor()
    out = console.launch({"workflow": "pr_review", "values": {"link": "https://github.com/acme/app/issues/7"}},
                         author="h", opener=fake)
    assert out["ok"] is False and "not a pull request" in out["error"] and fake.calls == []


@pytest.mark.parametrize("workflow, raw, said", [
    ("swarm", "https://example.atlassian.net/jira/browse/TASK-123", "Jira links are not supported yet"),
    ("swarm", "https://[github.com/a/b", "Not a valid link"),
    ("pr_review", "https://[github.com/a/b", "Not a valid link"),
], ids=["build-jira", "build-malformed", "review-malformed"])
def test_a_run_from_a_link_the_harness_cannot_work_from_is_refused_on_the_form_and_nothing_starts(
        monkeypatch, tmp_path, workflow, raw, said):
    _seed(monkeypatch, tmp_path)
    fake = _FakeConductor()
    out = console.launch({"workflow": workflow, "values": {"link": raw, "description": "fix it"}},
                         author="h", opener=fake)
    assert out["ok"] is False and said in out["error"] and fake.calls == []


def _tasks_named(node, name):
    if isinstance(node, dict):
        if node.get("name") == name and "taskReferenceName" in node:
            yield node
        for v in node.values():
            yield from _tasks_named(v, name)
    elif isinstance(node, list):
        for v in node:
            yield from _tasks_named(v, name)


def test_every_repository_link_reaches_the_workflows_intake_task():
    # launch refuses a link links.parse rejects because swarm_intake would fail it on every attempt: a form whose
    # workflow read its link some other way would have links refused that it could work from.
    import catalog
    with_link = [n for n, spec in catalog.CATALOG.items() if n in console.LAUNCH_TYPES
                 and n not in console.REVIEW_TYPES and any(f.name == "link" for f in spec.fields)]
    assert sorted(with_link) == ["chore", "deploy", "product", "qa", "swarm_coder"]
    for name in with_link:
        wf = json.loads((ROOT / "workers" / "workflows" / f"{name}.json").read_text())
        intake = list(_tasks_named(wf.get("tasks"), "chore_intake" if name == "chore" else "swarm_intake"))
        assert [t["inputParameters"].get("link") for t in intake] == ["${workflow.input.link}"], name


def test_a_review_posts_only_what_a_person_decides_with_the_comments_they_kept(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)
    fake = _FakeConductor({"rev-1": _review_run()})
    view = console.review_view(_review_run())
    assert view["waiting"] is True and view["actions"] == ["approve", "investigate", "revise", "stop"]
    assert [c["path"] for c in view["draft"]["comments"]] == ["a.py", "b.py"]
    # Request changes needs the note it posts; a question needs the question.
    assert "must change" in console.review_decide("rev-1", {"action": "revise"}, author="h", opener=fake)["error"]
    assert "question" in console.review_decide("rev-1", {"action": "investigate"}, author="h", opener=fake)["error"]
    out = console.review_decide("rev-1", {"action": "revise", "note": "Fix the retry.", "comments": [1]},
                                author="human:a@b", opener=fake, server_url="http://c/api")
    assert out["ok"] is True
    method, url, body = fake.calls[-1]
    assert method == "POST" and url == "http://c/api/tasks" and body["taskId"] == "t-9" and body["status"] == "COMPLETED"
    decided = body["outputData"]
    assert decided["action"] == "revise" and decided["feedback"] == "Fix the retry." and decided["by"] == "human:a@b"
    assert [c["path"] for c in decided["review"]["comments"]] == ["b.py"]  # only the comment kept
    # Approve with every comment: the gate's approve branch posts LGTM and these.
    console.review_decide("rev-1", {"action": "approve"}, author="h", opener=fake, server_url="http://c/api")
    approved = fake.calls[-1][2]["outputData"]
    assert approved["approved"] is True and len(approved["review"]["comments"]) == 2
    # A review not at its gate takes no decision.
    fake = _FakeConductor({"rev-1": _review_run(gate=False)})
    assert console.review_decide("rev-1", {"action": "stop"}, author="h", opener=fake)["ok"] is False


def test_the_review_list_says_what_was_posted_on_github():
    posted = {**_review_run("COMPLETED", gate=False), "output": {"publicationState": "published", "event": "REQUEST_CHANGES"}}
    row = console._run_row(posted)
    assert row["title"] == "Review of acme/app#7" and row["verdict"] == "REVIEW_CHANGES_REQUESTED"
    kept = {**_review_run("COMPLETED", gate=False), "output": {"publicationState": "suppressed"}}
    assert console._run_row(kept)["verdict"] == "REVIEW_NOT_POSTED"


def test_a_review_the_person_edited_is_posted_as_it_stands(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)
    fake = _FakeConductor({"rev-1": _review_run()})
    edited = {"summary": "Two things must change before this merges.",
              "comments": [{"path": "a.py", "line": "3", "body": "Make the retry idempotent."},
                           {"path": "c.py", "line": 12, "body": "Added by the person."}]}
    out = console.review_decide("rev-1", {"action": "revise", "review": edited}, author="human:a@b", opener=fake,
                                server_url="http://c/api")
    assert out["ok"] is True
    decided = fake.calls[-1][2]["outputData"]
    assert decided["final"] is True and decided["feedback"] == edited["summary"]
    assert decided["review"]["summary"] == edited["summary"]
    assert decided["review"]["comments"] == [
        {"path": "a.py", "line": 3, "body": "Make the retry idempotent.", "severity": "blocking"},
        {"path": "c.py", "line": 12, "body": "Added by the person.", "severity": "blocking"}]
    # A comment without its line, or Request changes without a message, is sent back to the person.
    bad = console.review_decide("rev-1", {"action": "revise", "review": {"summary": "x", "comments": [{"path": "a.py", "body": "y"}]}},
                                author="h", opener=fake)
    assert bad["ok"] is False and "comment 1" in bad["error"].lower()
    assert "message" in console.review_decide("rev-1", {"action": "revise", "review": {"summary": " ", "comments": []}},
                                              author="h", opener=fake)["error"]


def test_every_remaining_roadmap_step_can_be_built_in_one_run(monkeypatch):
    """A person can build a product's whole roadmap in one shot: one build run whose request names every remaining
    step, which the console reads as building all of them (no step offered again, no duplicate title)."""
    steps = ["## 1. Pipeline board (medium)\nThe board.", "## 2. Assign writers (small)\nAssign.",
             "## 3. Performance (large)\nViews and clicks."]
    monkeypatch.setattr(console, "_roadmap_steps", lambda run, **k: steps)
    whole = console.product_build_request("prod-1", step=2, every=True)
    assert "Build steps 2 to 3 of its roadmap (`product/roadmap.md`), all in this one run" in whole
    assert "## 2. Assign writers" in whole and "## 3. Performance" in whole and "## 1. Pipeline" not in whole
    assert console._step_key(whole) == ("2-3", "every remaining step")
    one = console.product_build_request("prod-1", step=2)
    assert console._step_key(one) == ("2", "assign writers")
    # the last step alone is just that step
    assert console._step_key(console.product_build_request("prod-1", step=3, every=True)) == ("3", "performance")


def test_a_run_started_from_merged_work_starts_from_the_checkout_and_unmerged_work_from_its_branch(tmp_path):
    """After a build was merged into master, QA and product reviews of it kept checking out its old branch and tested
    code master had moved past."""
    from common import git
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    run = lambda *a: git.git(repo, *a)  # noqa: E731
    base = run("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run("switch", "-q", "-c", "swarm/built")
    open(os.path.join(repo, "feature.txt"), "w").write("built\n")
    run("add", "feature.txt"); run("commit", "-q", "-m", "the build")
    built = run("rev-parse", "HEAD").stdout.strip()
    run("switch", "-q", base); run("merge", "-q", "--no-ff", "-m", "merge the build", "swarm/built")
    open(os.path.join(repo, "later.txt"), "w").write("merged since\n")
    run("add", "later.txt"); run("commit", "-q", "-m", "work merged after it")
    run("branch", "-D", "swarm/built")                                   # a merged branch may be gone
    path, merged = console.continuation_repo(repo, "swarm/built", built)
    assert merged and path == repo and os.path.isfile(os.path.join(path, "later.txt"))
    run("switch", "-q", "-c", "swarm/open")
    open(os.path.join(repo, "open.txt"), "w").write("not merged\n")
    run("add", "open.txt"); run("commit", "-q", "-m", "open work")
    run("switch", "-q", base)
    path, merged = console.continuation_repo(repo, "swarm/open")
    assert not merged and path != repo and os.path.isfile(os.path.join(path, "open.txt"))


def test_merged_work_recorded_in_a_worktree_is_judged_against_the_main_checkout(tmp_path):
    """Build R025 fixed a QA run, so it recorded QA's continuation worktree as its repository; asked of that
    worktree's HEAD, its merge into master went unseen and its product review started on the old branch."""
    from common import git
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    run = lambda *a: git.git(repo, *a)  # noqa: E731
    base = run("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run("branch", "qa/qa-1")
    qa_tree = git.continuation_checkout(repo, "qa/qa-1")                 # where the fix run was started
    run("switch", "-q", "-c", "swarm/fix-1")
    open(os.path.join(repo, "fix.txt"), "w").write("fixed\n")
    run("add", "fix.txt"); run("commit", "-q", "-m", "the fix")
    run("switch", "-q", base); run("merge", "-q", "--no-ff", "-m", "merge the fix", "swarm/fix-1")
    path, merged = console.continuation_repo(qa_tree, "swarm/fix-1")
    assert merged and os.path.realpath(path) == os.path.realpath(repo)


def test_a_product_page_says_what_the_run_is_doing_and_why_a_failing_step_is_retried():
    """Product review R130 failed its setup six times while its page sat empty."""
    wf = {"tasks": [{"referenceTaskName": "intake", "taskType": "SIMPLE", "status": "COMPLETED"},
                    {"referenceTaskName": "setup", "taskType": "SIMPLE", "status": "FAILED", "reasonForIncompletion": "boom"},
                    {"referenceTaskName": "setup", "taskType": "SIMPLE", "status": "SCHEDULED"}]}
    now = console.run_now(wf)
    assert now["step"] == "setup" and now["failures"] == 1 and now["reason"] == "boom"
    assert now["words"] == "preparing its copy of the code"


def test_the_theme_chooser_previews_each_theme_and_what_an_empty_choice_wears():
    status, ctype, body = console.handle_get("/api/theme-preview", {"id": ["warm"], "mode": ["dark"]})
    assert status == 200 and ctype == "image/png" and body[:8] == b"\x89PNG\r\n\x1a\n"
    assert console.handle_get("/api/theme-preview", {"id": ["neon"]})[0] == 404
    assert console.handle_get("/api/theme-preview", {"id": ["warm"], "mode": ["../x"]})[0] == 404
    build = console._theme_defaults("swarm")
    assert build["webapp-react-fastify"] == "factory-ui" and build["website-vite"] == "editorial" and build[""] == ""
    assert console._theme_defaults("product")[""] == "material-3"
    theme_field = next(f for l in console.launchers() for f in l["fields"] if f["name"] == "theme")
    assert theme_field["themeDefaults"]["mobile-flutter"] == "fluid"


def test_a_build_started_on_a_product_review_is_asked_to_fix_what_the_review_found(monkeypatch, tmp_path):
    """The console's "Fix what the review found" read the review run's `fixRequest` output, which the product workflow
    never carried: a fix started on review R105 asked to build roadmap step 1 instead."""
    from common import blackboard as sbb
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "bb"))
    review = {"verdict": "ready-with-fixes", "summary": "s", "journeys": [],
              "topThree": [{"title": "Delete has no visible label", "why": "w", "evidence": "e", "redline": ""}],
              "findings": [{"title": "Delete has no visible label", "area": "ui", "severity": "major", "impact": "high",
                            "expected": "a label", "actual": "red on red", "evidence": "shot.png", "fix": "drop .btn.dng",
                            "redline": ""}]}
    sbb.post_fact("rev-1", "harness", "product_round", {"round": 1, "stop": True, "review": review})
    text = console.review_fix_request("rev-1", blackboard_dir=str(tmp_path / "bb"))
    assert text.startswith("Fix what the product review found") and "Delete has no visible label" in text
    assert console.review_fix_request("no-review", blackboard_dir=str(tmp_path / "bb")) == ""


def test_a_teardown_removes_the_apps_worker_pool_and_registration_job_when_it_had_them(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path)
    cloud = _TeardownCloud()
    _teardown_setup(monkeypatch, tmp_path, cloud, "none", worker="npm run worker", register="npm run workflows:register")
    done = console.deploy_teardown("d3", {"confirm": "minecraft"}, author="human:a@b.c")
    assert done["ok"] and ("delete_worker_pool", "minecraft-worker") in cloud.calls
    assert ("delete_job", "minecraft-register") in cloud.calls and "deleted the worker pool minecraft-worker" in done["done"]


def test_the_run_page_links_to_the_runs_workflow_in_the_conductor_ui(monkeypatch):
    monkeypatch.delenv("CONDUCTOR_UI_URL", raising=False)
    monkeypatch.setenv("CONDUCTOR_SERVER_URL", "http://localhost:8080/api")
    assert console.conductor_ui_url("abc-1") == "http://localhost:8080/execution/abc-1"
    monkeypatch.setenv("CONDUCTOR_UI_URL", "https://conductor.example.com/")
    assert console.conductor_ui_url("abc-1") == "https://conductor.example.com/execution/abc-1"


def test_the_run_page_names_the_model_profile_and_the_backends_it_runs_on():
    snapshot = {"defaultProfile": "anthropic-standard", "profiles": {
        "google-standard": {"roles": {"plan": {"agent": "antigravity", "model": "gemini-4-carbon"},
                                      "code": {"tiers": [{"agent": "antigravity"}, {"agent": "codex"}]}}},
        "anthropic-standard": {"roles": {"plan": {"agent": "claude"}}}}}
    assert console.run_profile({"modelProfile": "google-standard", "modelPolicy": snapshot}) == {
        "name": "google-standard", "agents": ["antigravity", "codex"], "default": False}
    # No profile named: the snapshot's default is what the run resolved.
    assert console.run_profile({"modelPolicy": snapshot})["name"] == "anthropic-standard"
    # Started without a snapshot (the command line): the bundled default.
    assert console.run_profile({}) == {"name": "standard", "agents": [], "default": True}


def test_a_follow_up_on_a_pull_requests_branch_merges_there_and_opens_its_pull_request_into_that_pull_request(tmp_path):
    """A follow-up on an existing branch or pull request offered only `main`: its work belongs on the branch it started
    from, and its pull request goes into the pull request's real branch on GitHub, not the harness's local copy."""
    repo, wt, done = _delivered_repo(tmp_path)
    _git(repo, "remote", "add", "origin", "https://github.com/acme/pg.git")
    pr_run = {**done, "output": {**done["output"], "target": {"kind": "pull", "number": 7, "base": "master",
                                                              "headBranch": "feat/db", "headRepo": "acme/pg"}}}
    follow = repo / ".cc-worktrees" / "follow"
    _git(repo, "worktree", "add", "-b", "swarm/more-prognext", str(follow), "swarm/pg-database-progdone")
    (follow / "more.py").write_text("more\n")
    _git(follow, "add", ".")
    _git(follow, "commit", "-m", "more")
    nxt = {**done, "workflowId": "prog-next", "correlationId": "continue:prog-done", "output": {"sourceHandoff": {
        "sourceRepoPath": str(repo), "branch": "swarm/more-prognext", "originalBranch": "swarm/pg-database-progdone"}}}
    fake = _FakeConductor({"prog-done": pr_run, "prog-next": nxt}, start_id="ship-9")
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert (r["base"], r["chainBase"], r["prBase"]) == ("swarm/pg-database-progdone", "master", "feat/db")
    out = console.ship_run("prog-next", "pr", author="h", opener=fake, server_url="http://c/api")
    assert out["ok"] and fake.calls[-1][2]["input"]["base"] == "feat/db" and fake.calls[-1][2]["input"]["pushBase"] == ""
    # A pull request from a fork cannot be targeted from this repository: into that pull request's base instead.
    fake.runs["prog-done"] = {**pr_run, "output": {**pr_run["output"], "target": {**pr_run["output"]["target"],
                                                                                  "headRepo": "someone/pg"}}}
    assert console.run_result(nxt, opener=fake, server_url="http://c/api")["prBase"] == "master"
    # A line that began on master: the follow-up's pull request goes into master, and nothing else is pushed.
    fake.runs["prog-done"] = done
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert r["base"] == "master" and r["prBase"] == "master"
    console.ship_run("prog-next", "pr", author="h", opener=fake, server_url="http://c/api")
    assert fake.calls[-1][2]["input"]["base"] == "master" and fake.calls[-1][2]["input"]["pushBase"] == ""
    # Merging: the main branch first (the default), the branch the work started from as a choice, never a branch that
    # already has the work; and nothing at all once the main branch has it.
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert r["mergeTargets"][0] == "master" and "swarm/pg-database-progdone" in r["mergeTargets"]
    assert "swarm/more-prognext" not in r["mergeTargets"]
    out = console.ship_run("prog-next", "merge", author="h", opener=fake, into="swarm/pg-database-progdone")
    assert out["ok"] and out["into"] == "swarm/pg-database-progdone"
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert "swarm/pg-database-progdone" not in r["mergeTargets"] and r["mergeTargets"][0] == "master"
    assert console.ship_run("prog-next", "merge", author="h", opener=fake, into="nope")["ok"] is False
    out = console.ship_run("prog-next", "merge", author="h", opener=fake)
    assert out.get("into") == "master", out  # the default
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert r["mergeTargets"] == [] and r["actions"]["merge"] is False  # master has it: no merge offered


def _chain_of_three(tmp_path):
    """prog-done → second → third: each a follow-up of the one before, on a branch of its own, none merged."""
    repo, _, first = _delivered_repo(tmp_path)
    first = {**first, "startTime": 1_700_000_000_000}

    def follow(name, start, prior, at):
        path = repo / ".cc-worktrees" / name
        _git(repo, "worktree", "add", "-b", f"swarm/{name}", str(path), start)
        (path / f"{name}.py").write_text(name + "\n")
        _git(path, "add", ".")
        _git(path, "commit", "-m", name)
        return {**first, "workflowId": name, "correlationId": f"continue:{prior}", "startTime": at,
                "output": {"sourceHandoff": {"sourceRepoPath": str(path), "branch": f"swarm/{name}",
                                             "originalBranch": start}}}
    second = follow("second", "swarm/pg-database-progdone", "prog-done", 1_700_000_100_000)
    third = follow("third", "swarm/second", "second", 1_700_000_200_000)
    return repo, _FakeConductor({"prog-done": first, "second": second, "third": third})


def test_every_earlier_run_of_a_chain_says_it_was_superseded_and_names_the_newest_runs_branch(tmp_path):
    repo, fake = _chain_of_three(tmp_path)
    for run in ("prog-done", "second"):
        v = console.run_view(run, blackboard_dir=str(tmp_path / "bb"), opener=fake, server_url="http://c/api")
        by = v["latestWork"]["supersededBy"]
        assert by["id"] == "third" and by["branch"] == "swarm/third"
        assert by["worktree"] == str(repo / ".cc-worktrees" / "third")
    assert console.run_view("third", blackboard_dir=str(tmp_path / "bb"), opener=fake,
                            server_url="http://c/api")["latestWork"] is None
    # A follow-up that failed supersedes nothing: the run before it holds the latest work.
    fake.runs["third"] = {**fake.runs["third"], "status": "FAILED"}
    v = console.run_view("prog-done", blackboard_dir=str(tmp_path / "bb"), opener=fake, server_url="http://c/api")
    assert v["latestWork"]["supersededBy"]["id"] == "second"
    assert console.run_view("second", blackboard_dir=str(tmp_path / "bb"), opener=fake,
                            server_url="http://c/api")["latestWork"] is None


def test_whether_a_later_run_carried_the_work_on_is_asked_of_the_machine_that_has_its_repository(tmp_path, monkeypatch,
                                                                                                 capsys):
    """A console on another machine has none of the runs' branches: the check goes to each run's worker, as run_result
    does, and a worker it cannot ask is said in the log, not silently read as "not superseded"."""
    repo, fake = _chain_of_three(tmp_path)
    for name in ("second", "third"):  # their repositories are on the worker, not here
        fake.runs[name] = {**fake.runs[name], "taskToDomain": {"*": "alpha"}, "output": {"sourceHandoff": {
            **fake.runs[name]["output"]["sourceHandoff"], "sourceRepoPath": f"/on/alpha/{name}"}}}
    asked = []

    def on_alpha(op, domain, **args):
        if op != "carried_on":
            return console.NOT_REMOTE
        asked.append((domain, args["run"]))
        return {"branch": f"swarm/{args['run']}", "holds": True,
                "location": {"branch": f"swarm/{args['run']}", "worktree": f"/on/alpha/{args['run']}"}}
    monkeypatch.setattr(console, "worker_call", on_alpha)
    v = console.run_view("prog-done", blackboard_dir=str(tmp_path / "bb"), opener=fake, server_url="http://c/api")
    assert asked == [("alpha", "third")]
    assert v["latestWork"]["supersededBy"]["id"] == "third"
    assert v["latestWork"]["supersededBy"]["worktree"] == "/on/alpha/third"
    assert console.OPS["carried_on"] and "carried_on" in console.READ_OPS
    # The worker is offline: nothing is marked, and the log says which run could not be asked and why.
    monkeypatch.setattr(console, "worker_call", lambda op, domain, **a: (
        {"ok": False, "offline": True, "error": "The worker alpha is offline"} if op == "carried_on" else console.NOT_REMOTE))
    capsys.readouterr()
    v = console.run_view("prog-done", blackboard_dir=str(tmp_path / "bb"), opener=fake, server_url="http://c/api")
    assert v["latestWork"] is None
    err = capsys.readouterr().err
    assert "latest work of prog-done: could not check third: The worker alpha is offline" in err


def test_a_build_that_qa_tested_and_a_fix_build_carried_on_is_superseded_by_the_fix(tmp_path):
    """build → QA → fix build: the fix's branch starts from QA's, which holds the build's code, so the fix holds the
    latest work. A later build of the chain whose branch does not hold the build's work supersedes nothing."""
    repo, _, build = _delivered_repo(tmp_path)
    build = {**build, "startTime": 1_700_000_000_000}

    def run(name, kind, start, came_from, at):
        path = repo / ".cc-worktrees" / name
        _git(repo, "worktree", "add", "-b", f"{kind}/{name}", str(path), start)
        (path / f"{name}.py").write_text(name + "\n")
        _git(path, "add", ".")
        _git(path, "commit", "-m", name)
        return {**build, "workflowId": name, "workflowName": kind, "workflowType": kind, "correlationId": came_from,
                "startTime": at, "output": {"sourceHandoff": {"sourceRepoPath": str(path), "branch": f"{kind}/{name}",
                                                              "originalBranch": start}}}
    qa = run("q1", "qa", "swarm/pg-database-progdone", "qa:prog-done", 1_700_000_100_000)
    fix = run("fix1", "swarm", "qa/q1", "continue:q1", 1_700_000_200_000)
    elsewhere = run("other", "swarm", "master", "continue:q1", 1_700_000_300_000)  # newer, but not on the build's work
    fake = _FakeConductor({"prog-done": build, "q1": qa, "fix1": fix, "other": elsewhere})
    v = console.run_view("prog-done", blackboard_dir=str(tmp_path / "bb"), opener=fake, server_url="http://c/api")
    assert v["latestWork"]["supersededBy"]["id"] == "fix1"
    assert v["latestWork"]["supersededBy"]["branch"] == "swarm/fix1"
    assert console.run_view("fix1", blackboard_dir=str(tmp_path / "bb"), opener=fake,
                            server_url="http://c/api")["latestWork"] is None


def test_the_newest_runs_page_says_where_its_work_is_and_whether_the_main_checkout_has_it(tmp_path):
    repo, fake = _chain_of_three(tmp_path)
    third = fake.runs["third"]
    where = console.run_result(third, opener=fake, server_url="http://c/api")["location"]
    assert where["branch"] == "swarm/third" and where["commit"] == _git(repo, "rev-parse", "swarm/third")
    assert where["worktree"] == str(repo / ".cc-worktrees" / "third") and where["switch"] == ""  # checked out there
    assert (where["mainCheckout"], where["mainBranch"], where["inMain"]) == (str(repo), "master", False)
    _git(repo, "worktree", "remove", str(repo / ".cc-worktrees" / "third"))
    where = console.run_result(third, opener=fake, server_url="http://c/api")["location"]
    assert where["worktree"] == "" and where["switch"] == "git switch swarm/third"
    _git(repo, "merge", "-q", "--ff-only", "swarm/third")
    assert console.run_result(third, opener=fake, server_url="http://c/api")["location"]["inMain"] is True


def test_the_launch_form_says_why_a_follow_up_runs_in_a_worktree_or_in_the_main_checkout(tmp_path):
    repo, _, done = _delivered_repo(tmp_path)
    fake = _FakeConductor({"prog-done": done})
    r = console.run_result(done, opener=fake, server_url="http://c/api")
    assert "swarm/pg-database-progdone is not in master" in r["continueWhy"]
    assert str(repo / ".cc-worktrees" / "run-prog-done") in r["continueWhy"]  # where the branch is checked out
    _git(repo, "merge", "-q", "--ff-only", "swarm/pg-database-progdone")
    r = console.run_result(done, opener=fake, server_url="http://c/api")
    assert r["continueIn"] == str(repo) and "is in master" in r["continueWhy"]
    html = (ROOT / "console" / "console.html").read_text()
    assert "continueWhy" in html and "supersededBy" in html
    # The command goes to the clipboard from a data attribute: a ' in a branch name cannot end a JavaScript string.
    assert "copyText(this.dataset.copy," in html and "copyText('${esc(w.switch)}'" not in html


def test_work_rebased_into_the_main_branch_counts_as_merged(tmp_path):
    """Run 2 of the dogfood chain went to a worktree because `git pull --rebase` had rewritten run 1's commits in main."""
    repo, wt, done = _delivered_repo(tmp_path)
    _git(repo, "worktree", "remove", str(wt))
    (repo / "NOTES.md").write_text("someone else's work\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "upstream")
    _git(repo, "cherry-pick", "swarm/pg-database-progdone")  # the run's change, as another commit
    assert _git(repo, "rev-list", "master..swarm/pg-database-progdone") != ""  # not by its own commit
    assert console.continuation_target(str(repo), "swarm/pg-database-progdone") == (str(repo), True)
    assert "under other commits" in console.continuation_place(str(repo), "swarm/pg-database-progdone")["why"]
    # A change master took and then reverted is not in master.
    _git(repo, "revert", "--no-edit", "HEAD")
    assert console.continuation_target(str(repo), "swarm/pg-database-progdone")[1] is False
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    # A change master does not have is not merged, even with the rest of the branch rebased in.
    _git(repo, "switch", "-q", "swarm/pg-database-progdone")
    (repo / "more.py").write_text("more\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "more")
    _git(repo, "switch", "-q", "master")
    assert console.continuation_target(str(repo), "swarm/pg-database-progdone")[1] is False


def test_a_follow_up_of_a_follow_up_merges_where_the_line_of_work_started_not_into_the_previous_run(tmp_path):
    """R086 continued R197, which continued R263, which began on main: every run of the line merges and opens
    its pull request into main, where the line started, not into an earlier run's branch. Any local branch without the
    work can be typed in instead."""
    repo, wt, first = _delivered_repo(tmp_path)
    def follow(name, start, prior):
        path = repo / ".cc-worktrees" / name
        _git(repo, "worktree", "add", "-b", f"swarm/{name}", str(path), start)
        (path / f"{name}.py").write_text(name + "\n")
        _git(path, "add", ".")
        _git(path, "commit", "-m", name)
        return {**first, "workflowId": name, "correlationId": f"continue:{prior}", "output": {"sourceHandoff": {
            "sourceRepoPath": str(repo), "branch": f"swarm/{name}", "originalBranch": start}}}
    second = follow("second", "swarm/pg-database-progdone", "prog-done")
    third = follow("third", "swarm/second", "second")
    _git(repo, "branch", "elsewhere")
    fake = _FakeConductor({"prog-done": first, "second": second, "third": third})
    r = console.run_result(third, opener=fake, server_url="http://c/api")
    assert r["base"] == "master" and r["prBase"] == "master" and r["mergeTargets"][0] == "master"
    assert {"swarm/pg-database-progdone", "swarm/second"} <= set(r["mergeTargets"])  # still there to pick or type
    assert console.ship_run("third", "merge", author="h", opener=fake, into="elsewhere")["into"] == "elsewhere"  # typed
    assert console.ship_run("third", "merge", author="h", opener=fake, into="elsewhere")["ok"] is False  # has it now
    # The same for the middle run of the line.
    assert console.run_result(second, opener=fake, server_url="http://c/api")["base"] == "master"


def test_while_an_earlier_runs_pull_request_is_open_the_lines_work_goes_onto_its_branch(tmp_path, monkeypatch):
    """The working branch: the first run opened a pull request; while it is open, a follow-up merges into that branch
    (which updates the pull request) or opens its pull request into it. Once it is merged, back to the line's base."""
    repo, wt, first = _delivered_repo(tmp_path)
    _git(repo, "remote", "add", "origin", "https://github.com/acme/pg.git")
    first = {**first, "output": {**first["output"], "pullRequest": {"url": "https://github.com/acme/pg/pull/5", "number": 5}}}
    path = repo / ".cc-worktrees" / "more"
    _git(repo, "worktree", "add", "-b", "swarm/more", str(path), "swarm/pg-database-progdone")
    (path / "more.py").write_text("more\n")
    _git(path, "add", ".")
    _git(path, "commit", "-m", "more")
    nxt = {**first, "workflowId": "more", "correlationId": "continue:prog-done", "output": {"sourceHandoff": {
        "sourceRepoPath": str(repo), "branch": "swarm/more", "originalBranch": "swarm/pg-database-progdone"}}}
    fake = _FakeConductor({"prog-done": first, "more": nxt})
    states = {"https://github.com/acme/pg/pull/5": "OPEN"}
    monkeypatch.setattr(console, "pr_state", lambda url: states.get(url, ""))
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert r["base"] == "swarm/pg-database-progdone" and r["prBase"] == "swarm/pg-database-progdone"
    assert r["mergeTargets"][0] == "swarm/pg-database-progdone"  # the default: it updates the open pull request
    # Merging into it pushes it, so the open pull request has the work.
    import subprocess
    from common import github
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(repo, "remote", "set-url", "origin", str(bare))
    monkeypatch.setattr(github, "ensure_git_auth", lambda: None)
    out = console.ship_run("more", "merge", author="h", opener=fake)
    assert out["ok"] and out["into"] == "swarm/pg-database-progdone" and out["pushed"] is True
    assert _git(bare, "rev-parse", "swarm/pg-database-progdone") == _git(repo, "rev-parse", "swarm/more")
    # GitHub's copy moves on (a pull request merged into it there): the next merge takes that in first, then pushes.
    other = tmp_path / "other-clone"
    subprocess.run(["git", "clone", "-q", "-b", "swarm/pg-database-progdone", str(bare), str(other)], check=True)
    (other / "review.txt").write_text("a reviewer's commit\n")
    _git(other, "add", ".")
    _git(other, "commit", "-m", "review")
    _git(other, "push", "-q", "origin", "swarm/pg-database-progdone")
    path2 = repo / ".cc-worktrees" / "again"
    _git(repo, "worktree", "add", "-b", "swarm/again", str(path2), "swarm/more")
    (path2 / "again.py").write_text("again\n")
    _git(path2, "add", ".")
    _git(path2, "commit", "-m", "again")
    again = {**nxt, "workflowId": "again", "correlationId": "continue:more", "output": {"sourceHandoff": {
        "sourceRepoPath": str(repo), "branch": "swarm/again", "originalBranch": "swarm/more"}}}
    fake.runs["again"] = again
    out = console.ship_run("again", "merge", author="h", opener=fake)
    assert out["ok"] and out["tookFromGitHub"] == 1 and out["pushed"] is True, out
    pushed = _git(bare, "rev-parse", "swarm/pg-database-progdone")
    assert _git(repo, "merge-base", "--is-ancestor", "swarm/again", pushed) == "" and \
        subprocess.run(["git", "-C", str(bare), "cat-file", "-e", f"{pushed}:review.txt"]).returncode == 0
    states["https://github.com/acme/pg/pull/5"] = "MERGED"
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert r["base"] == "master" and r["mergeTargets"][0] == "master" and r["workingPr"] == ""


def test_a_merge_into_an_open_pull_requests_local_copy_is_pushed_to_that_pull_requests_real_branch(tmp_path, monkeypatch):
    """A line begun on someone's pull request works on a local copy (conductor/pr-1918-...): pushing that name would
    make a new branch on GitHub and leave the pull request as it was. From a fork it cannot be pushed at all."""
    repo, wt, done = _delivered_repo(tmp_path)
    _git(repo, "remote", "add", "origin", "https://github.com/acme/pg.git")
    url = "https://github.com/acme/pg/pull/7"
    pr_run = {**done, "output": {**done["output"], "target": {"kind": "pull", "number": 7, "base": "master", "url": url,
                                                              "headBranch": "feat/db", "headRepo": "acme/pg"}}}
    path = repo / ".cc-worktrees" / "more"
    _git(repo, "worktree", "add", "-b", "swarm/more", str(path), "swarm/pg-database-progdone")
    (path / "more.py").write_text("more\n")
    _git(path, "add", ".")
    _git(path, "commit", "-m", "more")
    nxt = {**done, "workflowId": "more", "correlationId": "continue:prog-done", "output": {"sourceHandoff": {
        "sourceRepoPath": str(repo), "branch": "swarm/more", "originalBranch": "swarm/pg-database-progdone"}}}
    monkeypatch.setattr(console, "pr_state", lambda u: "OPEN" if u == url else "")
    fake = _FakeConductor({"prog-done": pr_run, "more": nxt})
    r = console.run_result(nxt, opener=fake, server_url="http://c/api")
    assert (r["base"], r["workingPr"], r["workingPush"], r["prBase"]) == ("swarm/pg-database-progdone", url, "feat/db", "feat/db")
    fake.runs["prog-done"] = {**pr_run, "output": {**pr_run["output"], "target": {**pr_run["output"]["target"],
                                                                                  "headRepo": "someone/pg"}}}
    assert console.run_result(nxt, opener=fake, server_url="http://c/api")["workingPush"] == ""


def test_a_run_is_started_on_a_worker_domain_the_persons_own_by_default_and_a_follow_up_stays_on_its_runs(
        tmp_path, monkeypatch):
    """docs/workers.md: one Conductor, several worker machines; each run pinned to one (its checkout is there)."""
    import time as _time
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    # Which worker is chosen, and what the run is started with; where the start itself runs is worker_call's test.
    monkeypatch.setattr(console, "worker_call", lambda op, domain, **a: console.NOT_REMOTE)
    now = _time.time() * 1000
    two = [{"domain": "alpha", "lastPollTime": now}, {"domain": "beta", "lastPollTime": now}]
    fake = _FakeConductor(polldata=two)
    values = {"repoPath": str(tmp_path), "description": "build a thing"}
    # Two workers online and none chosen: the person is asked to pick.
    out = console.launch({"workflow": "swarm", "values": values}, author="human:a@b", opener=fake)
    assert out["ok"] is False and "Pick the worker" in out["error"] and "alpha" in out["error"]
    # Their own worker, once set, is the default while it is online.
    assert console.set_my_worker("human:a@b", "Beta")["worker"] == "beta"
    out = console.launch({"workflow": "swarm", "values": values}, author="human:a@b", opener=fake)
    assert out["ok"] and out["worker"] == "beta" and fake.calls[-1][2]["taskToDomain"] == {"*": "beta"}
    # A worker picked in the form wins.
    out = console.launch({"workflow": "swarm", "values": values, "worker": "alpha"}, author="human:a@b", opener=fake)
    assert fake.calls[-1][2]["taskToDomain"] == {"*": "alpha"}
    # Someone else, with no worker of their own, is asked; with one worker online it is that one.
    assert console.launch({"workflow": "swarm", "values": values}, author="human:c@d", opener=fake)["ok"] is False
    fake.polldata = [two[0]]
    out = console.launch({"workflow": "swarm", "values": values}, author="human:c@d", opener=fake)
    assert out["worker"] == "alpha"
    # A run started over, or shipped, stays on its run's worker.
    fake.runs["old"] = {"workflowId": "old", "workflowName": "swarm", "status": "FAILED", "input": values,
                        "taskToDomain": {"*": "beta"}}
    assert console.start_over("old", opener=fake)["ok"]
    assert fake.calls[-1][2]["taskToDomain"] == {"*": "beta"}
    # Shared mode (the system offered as a service): no domain at all.
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    console.launch({"workflow": "swarm", "values": values}, author="human:a@b", opener=fake)
    assert "taskToDomain" not in fake.calls[-1][2]


def test_the_workers_online_come_from_conductors_poll_data():
    import time as _time
    now = _time.time() * 1000
    fake = _FakeConductor(polldata=[{"domain": "alpha", "lastPollTime": now}, {"domain": "old", "lastPollTime": now - 3_600_000},
                                    {"lastPollTime": now}])
    assert console.workers_online(opener=fake) == ["alpha"]
    assert "taskType=console_op" in fake.calls[-1][1]


def test_a_console_reads_a_runs_repository_through_the_runs_own_worker_and_says_at_once_when_it_is_offline(monkeypatch):
    """docs/workers.md: the console may be on a machine with none of the runs' checkouts. What needs a run's disk is
    done by the worker in the run's domain (a console_op run there); an offline worker is named, nothing is started."""
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    monkeypatch.setattr(console, "_OP_CACHE", {})
    monkeypatch.setattr(console, "_online_now", lambda: ["alpha"])
    started, polls = [], []

    def conductor(method, path, body=None, **kw):
        if method == "POST":
            started.append(body)
            return 200, f"op-{len(started)}"
        polls.append(path)
        done = len(polls) % 2 == 0          # the first poll finds it running, the next finished
        return 200, {"status": "COMPLETED" if done else "RUNNING", "output": {"result": {"ok": True, "n": len(started)}}}
    monkeypatch.setattr(console, "_conductor", conductor)
    monkeypatch.setattr(console, "OP_POLL_S", 0)
    # Here: no domain, this machine's own domain, or domains off.
    assert console.worker_call("files", "", run="r") is console.NOT_REMOTE
    assert console.worker_call("files", "test-worker", run="r") is console.NOT_REMOTE
    # Another machine: a console_op run in its domain, waited on until it finishes.
    assert console.worker_call("files", "alpha", run="r", dir="src") == {"ok": True, "n": 1}
    assert started[0] == {"name": "console_op", "input": {"op": "files", "args": {"run": "r", "dir": "src"}},
                          "taskToDomain": {"*": "alpha"}}
    # A read asked again at once is answered from the display cache; a change clears that worker's reads.
    assert console.worker_call("files", "alpha", run="r", dir="src") == {"ok": True, "n": 1} and len(started) == 1
    console.worker_call("merge_one_branch", "alpha", run="r", branch="x")
    assert console.worker_call("files", "alpha", run="r", dir="src")["n"] == 3
    # Offline: answered at once with the worker's name, and no request is started.
    out = console.worker_call("files", "beta", run="r")
    assert out["offline"] and out["worker"] == "beta" and "beta is offline" in out["error"] and len(started) == 3
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    assert console.worker_call("files", "beta", run="r") is console.NOT_REMOTE


def test_a_worker_runs_only_the_consoles_listed_operations_and_runs_them_locally(monkeypatch):
    seen = []
    monkeypatch.setitem(console.OPS, "files", lambda **a: seen.append(
        console.worker_call("files", "elsewhere", **a)) or "done")
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    assert console.run_op("files", {"run": "r"}) == "done"
    assert seen == [console.NOT_REMOTE]      # on the worker, the function runs here, never sent on again
    with pytest.raises(ValueError, match="not an operation"):
        console.run_op("os.system", {"cmd": "rm -rf /"})


def test_the_console_op_task_answers_with_the_operations_result_and_fails_terminally_on_an_unknown_one(monkeypatch):
    from conductor.client.http.models.task import Task
    from swarm import console_ops
    monkeypatch.setattr(console_ops, "_console", lambda: console)
    monkeypatch.setitem(console.OPS, "repo_state", lambda folder: {"hasCode": folder == "/x"})
    task = Task(input_data={"op": "repo_state", "args": {"folder": "/x"}}, task_id="t", workflow_instance_id="w")
    result = console_ops.console_op(task)
    assert str(result.status).endswith("COMPLETED") and result.output_data["result"] == {"hasCode": True}
    bad = console_ops.console_op(Task(input_data={"op": "nope", "args": {}}, task_id="t", workflow_instance_id="w"))
    assert "FAILED" in str(bad.status)


def test_a_run_started_by_a_request_running_on_a_worker_is_started_on_that_worker(monkeypatch):
    """An integration of a branch no run made is started by the worker that has the repository (a console_op there):
    with no earlier run to follow, it runs on that machine, never on 'my worker' or the only one online."""
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    monkeypatch.setattr(console, "workers_online", lambda **k: ["alpha", "test-worker"])
    monkeypatch.setattr(console, "my_worker", lambda author: "alpha")
    assert console.launch_domain({}, "human:a@b") == ("alpha", "")
    console._ON_WORKER.local = True
    try:
        assert console.launch_domain({}, "human:a@b") == ("test-worker", "")
    finally:
        console._ON_WORKER.local = False


def test_a_follow_up_is_titled_and_briefed_in_the_persons_own_words_not_the_harnesss_preamble():
    """Every follow-up was titled 'Follow-up to an earlier swarm run ("A Python…' and none could be told apart (R180)."""
    asked = "Add a --bytes flag to wordcount.py that prints the byte count instead, with a unit test."
    text = ('Follow-up to an earlier swarm run ("A Python command-line tool…"). Its delivered work is already in this '
            'repository on branch swarm/x: build on it, keep what works, and do not rebuild what exists.\n\n' + asked)
    assert console._title("swarm", {"description": text}) == asked
    assert console.brief_of({"description": text}) == {"text": asked, "full": text}
    fresh = "# A CRM\n\nFor a five-person sales team:\n- contacts\n- deals"
    assert console.brief_of({"description": fresh}) == {"text": fresh}
    assert console.brief_of({"focus": "the checkout flow"}) == {"text": "the checkout flow"}
    assert console.brief_of({}) == {"text": ""}


def test_the_run_header_names_only_the_pull_requests_still_open(monkeypatch):
    states = {"https://github.com/a/b/pull/7": "OPEN", "https://github.com/a/b/pull/8": "MERGED"}
    monkeypatch.setattr(console, "pr_state", lambda url: states.get(url, ""))
    own = {"url": "https://github.com/a/b/pull/7", "draft": True}
    assert console.open_prs(own, "") == [{"url": own["url"], "number": 7, "which": "run", "draft": True}]
    assert console.open_prs({"url": "https://github.com/a/b/pull/8"}, "") == []
    # The line's working pull request was found open already; the same one is named once.
    assert [p["which"] for p in console.open_prs({}, "https://github.com/a/b/pull/9")] == ["line"]
    assert len(console.open_prs(own, own["url"])) == 1


def test_a_follow_up_in_the_run_list_is_listed_by_its_ask_although_the_search_row_cuts_its_request(monkeypatch):
    full = {"description": 'Follow-up to an earlier swarm run ("Kafka wor…"). Its work is on branch x: build on it, '
                           'keep what works.\n\n1. think about edge cases, pods going down half-way'}
    monkeypatch.setattr(console, "_INPUTS", {})
    monkeypatch.setattr(console, "_get_run", lambda run, **k: {"input": full})
    row = {"workflowId": "f1", "workflowType": "swarm", "status": "COMPLETED", "output": "{verdict=DELIVERED}",
           "input": '{description=Follow-up to an earlier swarm run ("Kafka wor…"). Its work is on branch x: build on it, keep}'}
    assert console._run_row(row)["title"] == "1. think about edge cases, pods going down half-way"


def test_saving_the_supervisor_keeps_its_conductor_schedule_in_step_and_run_now_starts_a_check_on_its_worker(monkeypatch):
    """docs/SUPERVISOR.md: one schedule, pinned to the supervisor's worker, paused while it is off; never a version."""
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    calls = []

    def conductor(method, path, body=None, **kw):
        calls.append((method, path, body))
        return (200, "check-1") if path == "/workflow" else (200, {})
    monkeypatch.setattr(console, "_conductor", conductor)
    monkeypatch.setattr(console, "my_worker", lambda author: "personal")
    monkeypatch.setattr(console.worker_domain, "local", lambda: "alpha")
    out = console.save_supervisor({"enabled": True, "everyMinutes": 1, "model": "claude-sonnet-5-5"}, "human:a@b")
    assert out["ok"] and out["worker"] == "alpha" and out["cron"] == "0 0/1 * ? * *"
    method, path, body = calls[-1]
    assert (method, path) == ("POST", "/scheduler/schedules") and body["paused"] is False
    assert body["startWorkflowRequest"]["taskToDomain"] == {"*": "alpha"} and "version" not in body["startWorkflowRequest"]
    console.save_supervisor({"enabled": False, "worker": "beta"}, "human:a@b")
    assert calls[-1][2]["paused"] is True and calls[-1][2]["startWorkflowRequest"]["taskToDomain"] == {"*": "beta"}
    assert console.save_supervisor({"everyMinutes": 0}, "human:a@b")["ok"] is False
    assert console.run_supervisor_now("human:a@b") == {"ok": True, "run": "check-1"}
    assert calls[-1][2] == {"name": "supervisor", "input": {"force": "true"}, "correlationId": "software_factory_supervisor",
                            "taskToDomain": {"*": "beta"}}
    view = console.supervisor_view("human:a@b")
    assert view["config"]["model"] == "claude-sonnet-5-5" and view["worker"] == "beta"


def test_a_running_measurement_shows_each_check_task_and_the_step_it_is_at():
    """The ``measure`` workflow (workers/swarm/measure.py): its check tasks are the run page's checks strip."""
    import swarm_state
    child = {"workflowId": "m1", "tasks": [
        {"referenceTaskName": "prepare", "taskType": "measure_prepare", "status": "COMPLETED"},
        {"referenceTaskName": "check_api", "taskType": "check_run", "status": "COMPLETED", "inputData": {"checks": ["api"]},
         "outputData": {"results": [{"id": "api", "command": "sh api.sh", "exitCode": 0, "seconds": 4.2}]}},
        {"referenceTaskName": "check_ui", "taskType": "check_run", "status": "COMPLETED", "inputData": {"checks": ["ui"]},
         "outputData": {"results": [{"id": "ui", "command": "sh ui.sh", "exitCode": 1, "seconds": 2, "output": "boom"}]}},
        {"referenceTaskName": "check_gradle_lane", "taskType": "check_run", "status": "IN_PROGRESS",
         "startTime": 1, "inputData": {"checks": ["unit", "lint"]}, "outputData": {}},
        {"referenceTaskName": "settle", "taskType": "measure_settle", "status": "SCHEDULED"}]}
    wf = {"workflowId": "run", "status": "RUNNING", "tasks": [
        {"referenceTaskName": "measure__3", "taskType": "SUB_WORKFLOW", "status": "IN_PROGRESS", "subWorkflowId": "m1"}]}
    import unittest.mock as mock
    with mock.patch.object(swarm_state, "_workflow", lambda run, *a, **k: child):
        m = swarm_state.measuring(wf)
        words = swarm_state.measure_words(wf)
    assert m["round"] == 3 and m["running"] is True and m["pass"] == "again alone"
    assert [(c["id"], c["status"]) for c in m["checks"]] == [("api", "passed"), ("ui", "failed"), ("unit", "running"), ("lint", "running")]
    assert m["checks"][1]["tail"] == "boom" and "2 of 4 checks done" in words


def test_a_stopped_run_can_be_continued_from_its_branch_with_what_its_agents_left_committed(tmp_path):
    """Run face0016, stopped to start fresh: "reported no result branch to continue from" (2026-12-03)."""
    import subprocess
    sys.path.insert(0, str(ROOT / "workers"))
    from common import git
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    clone = str(tmp_path / "clone")
    subprocess.run(["git", "clone", "-q", repo, clone], check=True)
    git.git(clone, "checkout", "-q", "-b", "swarm/x")
    open(os.path.join(clone, "made.txt"), "w").write("left by an agent\n")       # never committed: the run was stopped
    wf = {"input": {"repoPath": repo}, "tasks": [{"referenceTaskName": "setup", "outputData": {"branch": "swarm/x", "workdir": clone}}]}
    h = console.stopped_handoff(wf)
    assert h["branch"] == "swarm/x" and h["stopped"] is True
    assert "made.txt" in git.git(repo, "ls-tree", "-r", "--name-only", "swarm/x").stdout   # in the repository, committed


def test_each_run_gets_one_short_title_distinct_in_its_repository_made_once_and_kept(tmp_path, monkeypatch):
    """Twenty follow-ups were named "good work so far. can you ensure this is conductor first…" (2026-12-03)."""
    import titles
    calls = []

    class Client:
        class messages:
            @staticmethod
            def create(**kw):
                calls.append(kw)
                return type("R", (), {"content": [type("B", (), {"type": "text", "text": '{"title": "Make CI runners Conductor-native."}'})()]})()
    t = titles.ensure("run-a", "good work so far. can you ensure this is conductor first", kind="swarm", repo="git_runners",
                      others=["Make CI runners Conductor-native"], client=Client)
    assert t == "Make CI runners Conductor-native (2)"                 # cleaned, and distinct in its repository
    assert "Make CI runners Conductor-native" in calls[0]["messages"][0]["content"]   # the model is told the others
    assert titles.ensure("run-a", "anything", kind="swarm", repo="r", others=[], client=Client) == t and len(calls) == 1
    assert titles.clean("x" * 80).endswith("…") and len(titles.clean("x" * 80)) == 60
    monkeypatch.setenv("SWARM_TITLES", "on")
    monkeypatch.setattr(console, "_TITLES", {"run-b": "Native undo for CI runs"})
    assert console.run_title("run-b", kind="swarm", repo="r", child=False, fallback="good work so far") == "Native undo for CI runs"
    assert console.run_title("child", kind="swarm", repo="r", child=True, fallback="api team") == "api team"


def test_the_run_page_marks_ask_unavailable_with_its_reason_when_the_console_has_no_claude_credential(monkeypatch, tmp_path, no_claude_credential):
    """The page offered "ask" on a host whose only Claude credential was the workers' Claude Code login, and every
    question failed. The run payload says whether the console can answer, and why not, so the page can say so."""
    bb, cid = _seed(monkeypatch, tmp_path)
    ask = console.run_view(cid, blackboard_dir=bb, opener=_FakeConductor({}), server_url="http://c/api")["ask"]
    assert ask["ok"] is False and "ANTHROPIC_API_KEY or an Anthropic SDK sign-in" in ask["reason"]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    ask = console.run_view(cid, blackboard_dir=bb, opener=_FakeConductor({}), server_url="http://c/api")["ask"]
    assert ask == {"ok": True, "reason": "", "source": "ANTHROPIC_API_KEY"}
    assert console.settings_view()["consoleClaude"]["source"] == "ANTHROPIC_API_KEY"


def test_with_no_claude_credential_no_title_is_attempted_and_the_run_keeps_its_first_line(monkeypatch, tmp_path, capsys, no_claude_credential):
    """With no credential every run tried for a title, failed and logged it again every ``TITLE_RETRY_S``. The
    startup log says it once; the titler makes no attempt and the list keeps the request's first line."""
    import titles
    monkeypatch.setattr(console, "_title_line", lambda run: [])
    monkeypatch.setattr(console, "_input_of", lambda run: pytest.fail("the run's input was read for no title"))
    monkeypatch.setattr(titles, "ensure", lambda *a, **k: pytest.fail("a title was attempted with no credential"))
    assert console._title_one("run-t", "swarm") == "" and console._title_one("run-u", "swarm") == ""
    assert "no title" not in capsys.readouterr().err


def test_a_chore_title_uses_its_request_without_queuing_a_model_call(monkeypatch):
    monkeypatch.setattr(console, "_TITLE_WANTED", {})
    assert console.run_title("chore-test", kind="chore", repo="sample", child=False, fallback="List tracked files") == "List tracked files"
    assert not console._TITLE_WANTED


def test_chore_profile_defaults_can_be_overridden_without_changing_builds(tmp_path):
    settings = console.settings_view()["models"]["data"]
    assert not console.save_models({"data": {**settings, "choreProfile": "missing"}})["ok"]
    assert console.save_models({"data": {**settings, "choreProfile": "google-standard"}})["ok"]
    form = next(item for item in console.launchers() if item["workflow"] == "chore")
    field = next(f for f in form["fields"] if f["name"] == "modelProfile")
    assert field["kind"] == "enum" and "google-standard" in field["labels"][0]
    for workflow, explicit, expected in (("chore", "", "google-standard"), ("chore", "openai-standard", "openai-standard"),
                                        ("swarm", "", settings["defaultProfile"])):
        fake = _FakeConductor()
        result = console.launch({"workflow": workflow, "values": {"repoPath": str(tmp_path), "description": "list files",
                                                                  "modelProfile": explicit}},
                                author="h", opener=fake, server_url="http://c/api")
        assert result["ok"], result
        sent = fake.calls[-1][2]["input"]
        assert sent["modelProfile"] == expected and "choreProfile" not in sent["modelPolicy"]
        from common.model_policy import resolve_model_policy
        assert resolve_model_policy(sent)["profile"] == expected
    assert console.save_models({"data": settings})["ok"]
    assert console.launch({"workflow": "chore", "values": {"repoPath": str(tmp_path), "tool": "list-tracked-files",
                                                           "modelProfile": "missing"}}, author="h")["ok"] is False


def test_follow_up_chore_uses_the_recorded_commit_and_result_without_a_source_handoff(monkeypatch, tmp_path):
    from common import git
    from swarm.chores import checkout

    repo = str(tmp_path / "source")
    parent = checkout({"repoPath": repo}, "first")
    prior = {"workflowName": "chore", "status": "COMPLETED", "output": {
        **parent, "head": parent["base"], "sourceHandoff": {}, "plan": {"command": "printf 42"},
        "outcome": "Command passed", "summary": "42"}}
    monkeypatch.setattr(console, "_get_run", lambda *args, **kwargs: prior)
    (tmp_path / "source" / "later").write_text("after the parent completed")
    git.commit(repo, "Advance checkout")
    values = console.prepare_continuation("first", {"command": "git status", "link": "ignored"}, "chore")
    assert values["link"] == "" and values["choreParent"]["summary"] == "42"
    child = checkout(values, "next")
    assert child["base"] == parent["base"] and child["mergeBranch"] == parent["branch"]
    assert child["branch"] != parent["branch"]
    assert not (Path(child["workdir"]) / "later").exists()
    prior["status"] = "RUNNING"
    with pytest.raises(ValueError, match="still working"):
        console.prepare_continuation("first", {}, "chore")


def test_project_spend_includes_separate_asks_and_worktrees_and_counts_delegated_calls_once(tmp_path, monkeypatch):
    from common import usage
    monkeypatch.setenv("FACTORY_USAGE_DIR", str(tmp_path))

    def row(wid, path="", *, parent="", origin="", domain="workstation", spent=None):
        return {"workflowId": wid, "workflowType": "swarm", "input": {"repoPath": path},
                "taskToDomain": {"*": domain}, "parentWorkflowId": parent, "correlationId": origin,
                "output": {"spendUsd": spent}, "status": "COMPLETED"}

    runs = [row("a", "/projects/jvm", spent=99), row("team", parent="a"),
            row("b", "/projects/jvm/.cc-worktrees/chore", spent=0.75), row("c", origin="qa:a", spent=0),
            row("other", "/other/jvm", spent=50), row("other-host", "/projects/jvm", domain="other", spent=50)]
    rows = {r["workflowId"]: r for r in runs}
    for wid, amount in [("a", 1.23), ("team", 0.12)]:
        usage.record(wid, wid, "claude", "model", {"cost_usd": amount}, author="test")
    assert console.project_spend(rows["b"], rows) == {"usd": 2.1, "asks": 3}
    assert console.project_spend(rows["a"], rows, project_runs=["a", "c"]) == {"usd": 1.35, "asks": 2}
    assert console.project_spend(rows["a"], None) is None


def test_project_history_fetches_every_page_and_discards_an_incomplete_search(monkeypatch):
    first = {"workflowId": "old"}
    pages = [{"results": [first], "totalHits": 2}, {"results": [{"workflowId": "new"}], "totalHits": 2}]

    def search(method, path, **kwargs):
        return 200, pages[1 if "start=1&" in path else 0]

    monkeypatch.setattr(console, "_conductor", search)
    assert set(console.project_rows(opener=object())) == {"old", "new"}
    pages[1] = {"results": [], "totalHits": 2}
    assert console.project_rows(opener=object()) is None

