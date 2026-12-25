"""Board-aware console layer (roadmap Phase 2, §4.8): projection + steering over the shared boards.

The console reuses the workers' pure board read-model, so these tests assert the projection renders the
kanban/rollup and that each steering action is a real authored board write the next standup can read.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "console"))
sys.path.insert(0, str(ROOT / "workers"))

import board as console_board  # noqa: E402
from common import team_board as tb  # noqa: E402


def _isolate(monkeypatch, tmp_path):
    d = str(tmp_path / "bb")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", d)
    return d


def test_project_and_render_board(monkeypatch, tmp_path):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-ui"
    tb.post_item(cid, "lead", {"id": "email", "title": "Email channel", "files": ["registry.py"]})
    tb.post_item(cid, "lead", {"id": "sms", "title": "SMS channel", "files": ["registry.py"]})
    tb.set_state(cid, "lead", "email", tb.DONE)
    tb.set_state(cid, "lead", "sms", tb.IN_PROGRESS, assignee="sms")
    tb.post_lesson(cid, "email", "registry uses append-only register()", confidence="high")

    view = console_board.project_board(cid, blackboard_dir=bb)
    assert view["rollup"]["done"] == 1 and view["rollup"]["total"] == 2
    # in_progress sorts before done.
    assert [it["id"] for it in view["items"]] == ["sms", "email"]


# ─────────────── the Textual screen drives the same writes as the web console ───────────────
import pytest  # noqa: E402


# ─────────────── plain-language steering: just send the message ───────────────
import steer_message  # noqa: E402


def _seed_routing_board(cid):
    from common import blackboard
    blackboard.post_fact(cid, 'human:ops@example.com', 'launched', {})
    tb.post_item(cid, "lead", {"id": "circle", "title": "circle area"})
    tb.post_item(cid, "lead", {"id": "square", "title": "square area"})
    tb.set_state(cid, "lead", "square", tb.IN_PROGRESS)
    tb.post_directive(cid, "human:ops@example.com", "circle", "use 3.14 for pi", authority="human")
    return tb.fold_board(cid)["directives"][-1]["id"]


def test_message_is_routed_verbatim_and_validated(monkeypatch, tmp_path):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-msg"
    old = _seed_routing_board(cid)
    seen = {}

    def fake(message, ctx, client=None):
        seen["ctx"] = ctx
        return {"reply": "Stopping square and replacing the pi rule.",
                "actions": [{"action": "stop", "run": cid, "item": "square", "directive": ""},
                            {"action": "replace", "run": cid, "item": "", "directive": old},
                            {"action": "accept", "run": cid, "item": "ghost", "directive": ""}]}
    monkeypatch.setattr(steer_message, "_ask_claude", fake)
    msg = "stop square, it is wrong; and use math.pi, not 3.14"
    res = steer_message.send(cid, msg, author="human:ops@example.com", blackboard_dir=bb)

    assert res["ok"] and res["interpretedBy"] == "claude"
    assert [(a["action"], a["item"]) for a in res["actions"]] == [("stop", "square"), ("replace", "circle")]
    assert {i["id"] for i in seen["ctx"]["items"]} == {"circle", "square"}
    board = tb.fold_board(cid)
    stop = [d for d in board["directives"] if d.get("urgency") == "blocking"][-1]
    assert stop["target"] == "square" and stop["text"] == msg and stop["by"] == "human:ops@example.com"
    live = {d["id"]: d for d in tb.active_directives(board["directives"])}
    assert old not in live and any(d["text"] == msg and d["target"] == "circle" for d in live.values())
    assert "stop → square" in steer_message.describe(res)


def test_message_falls_back_to_the_whole_team(monkeypatch, tmp_path):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-msg-fb"
    _seed_routing_board(cid)

    def broken(message, ctx, client=None):
        raise ConnectionError("no network")
    monkeypatch.setattr(steer_message, "_ask_claude", broken)
    res = steer_message.send(cid, "prefer small functions", author="human:ops@example.com", blackboard_dir=bb)
    assert res["ok"] and res["interpretedBy"] == "fallback" and "ConnectionError" in res["note"]
    d = tb.fold_board(cid)["directives"][-1]
    assert d["target"] == "team" and d["text"] == "prefer small functions"


def test_console_message_action_requires_token_and_routes(monkeypatch, tmp_path):
    import json as _json
    import app as console
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-msg-console"
    _seed_routing_board(cid)
    monkeypatch.setattr(steer_message, "_ask_claude", lambda m, c, client=None: {
        "reply": "Guidance for circle.", "actions": [{"action": "nudge", "run": cid, "item": "circle", "directive": ""}]})
    body = _json.dumps({"run": cid, "action": "message", "text": "add a docstring"}).encode()
    status, _, _ = console.handle_post("/api/steer", body, bb, headers={})
    assert status == 401
    status, _, raw = console.handle_post("/api/steer", body, bb, headers={"Authorization": "Bearer test-token"})
    out = _json.loads(raw)
    assert status == 200 and out["ok"] and "nudge → circle" in out["summary"]
    assert tb.fold_board(cid)["directives"][-1]["target"] == "circle"


def test_routed_reopen_carries_the_message(monkeypatch, tmp_path):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-msg-reopen"
    _seed_routing_board(cid)
    tb.set_state(cid, "lead", "circle", tb.DONE)
    monkeypatch.setattr(steer_message, "_ask_claude", lambda m, c, client=None: {
        "reply": "Reopening circle.", "actions": [{"action": "reopen", "run": cid, "item": "circle", "directive": ""}]})
    res = steer_message.send(cid, "circle must reject a negative radius", author="human:ops@example.com",
                             blackboard_dir=bb)
    board = tb.fold_board(cid)
    assert res["ok"] and board["items"]["circle"]["state"] == tb.REOPENED
    d = board["directives"][-1]
    assert d["target"] == "circle" and d["text"] == "circle must reject a negative radius"


def test_not_team_work_posts_nothing(monkeypatch, tmp_path):
    """A request the coding agents cannot carry out ("start the server for me") is answered, not posted
    as a constraint an agent would have to push back on."""
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-msg-none"
    _seed_routing_board(cid)
    before = len(tb.fold_board(cid)["directives"])
    monkeypatch.setattr(steer_message, "_ask_claude", lambda m, c, client=None: {
        "reply": "Not sent: starting the server is not something the coding agents can do.",
        "actions": [{"action": "none", "run": cid, "item": "", "directive": ""}]})
    res = steer_message.send(cid, "when ready, start the server on port 1234", author="human:ops@example.com",
                             blackboard_dir=bb)
    assert res["ok"] and res["actions"] == [] and len(tb.fold_board(cid)["directives"]) == before
    assert "not sent to the team" in steer_message.describe(res)


# ─────────────── state on demand: snapshot, questions, API, chat ───────────────
import swarm_state  # noqa: E402


class _FakeAnthropic:
    """Records the request; answers with fixed text (no network)."""

    def __init__(self, text):
        self.text, self.requests = text, []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.requests.append(kw)
                block = type("B", (), {"type": "text", "text": outer.text})()
                return type("R", (), {"stop_reason": "end_turn", "content": [block]})()
        self.beta = type("Beta", (), {"messages": _Messages()})()


def _no_conductor(req):
    raise OSError("no server in tests")


def test_ask_answers_from_the_snapshot_with_named_item_timelines(monkeypatch, tmp_path):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-ask"
    _seed_routing_board(cid)
    fake = _FakeAnthropic("square is in progress; circle has not started.")
    monkeypatch.setattr(swarm_state, "_workflow", lambda *a, **k: {})
    got = swarm_state.ask(cid, "what is square doing?", blackboard_dir=bb, client=fake)
    assert got["ok"] and got["answer"].startswith("square is in progress")
    sent = fake.requests[0]["messages"][0]["content"]
    assert '"square"' in sent and "Item timelines" in sent and "what is square doing?" in sent


def test_a_question_in_the_message_box_is_answered_not_posted(monkeypatch, tmp_path):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-q"
    _seed_routing_board(cid)
    before = len(tb.fold_board(cid)["directives"])
    monkeypatch.setattr(steer_message, "_ask_claude", lambda m, c, client=None: {
        "reply": "", "actions": [{"action": "answer", "run": cid, "item": "", "directive": ""}]})
    monkeypatch.setattr(swarm_state, "ask", lambda run, q, **k: {"ok": True, "answer": "2 items, none done yet."})
    res = steer_message.send(cid, "where are we?", author="human:ops@example.com", blackboard_dir=bb)
    assert res["ok"] and res["answer"] == "2 items, none done yet." and res["actions"] == []
    assert len(tb.fold_board(cid)["directives"]) == before
    assert "2 items, none done yet." in steer_message.describe(res)


def test_console_state_is_open_and_ask_requires_a_token(monkeypatch, tmp_path):
    import json as _json
    import app as console
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-api"
    _seed_routing_board(cid)
    monkeypatch.setattr(swarm_state, "_workflow", lambda *a, **k: {})
    status, _, raw = console.handle_get("/api/state", {"run": [cid]}, bb)
    assert status == 200 and _json.loads(raw)["progress"]["total"] == 2
    body = _json.dumps({"run": cid, "question": "how is it going?"}).encode()
    assert console.handle_post("/api/ask", body, bb, headers={})[0] == 401
    monkeypatch.setattr(swarm_state, "ask", lambda run, q, **k: {"ok": True, "answer": f"{run}: fine"})
    status, _, raw = console.handle_post("/api/ask", body, bb, headers={"Authorization": "Bearer test-token"})
    assert status == 200 and _json.loads(raw)["answer"] == f"{cid}: fine"


def test_snapshot_carries_the_runs_retrospective_once_it_ran(monkeypatch, tmp_path):
    from common import blackboard as bbx
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-retro"
    _seed_routing_board(cid)
    assert swarm_state.snapshot(cid, blackboard_dir=bb, opener=_no_conductor)["retrospective"] is None
    bbx.post_fact(cid, "retrospective", "retrospective", {
        "summary": "st-lru was refused store.go", "learnings": [
            {"scope": "process", "text": "slice write roots to the criteria"},
            {"scope": "repo", "text": "Stats lives in store/stats.go"}],
        "refused": [{"scope": "process", "text": "test at threshold-1 and at threshold", "reason": "repeats L6ca977, on file"}]})
    snap = swarm_state.snapshot(cid, blackboard_dir=bb, opener=_no_conductor)
    assert snap["retrospective"]["refused"] == [{"reason": "repeats L6ca977, on file",
                                                 "text": "test at threshold-1 and at threshold"}]
    assert snap["retrospective"]["summary"] == "st-lru was refused store.go"
    assert snap["retrospective"]["recorded"] == 2 and snap["retrospective"]["learnings"][1]["scope"] == "repo"
    assert "retrospective recorded 2 learning(s)" in snap["summary"]


def test_the_run_page_shows_per_role_the_learnings_given_and_applied(monkeypatch, tmp_path):
    from common import retrospective
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-used"
    _seed_routing_board(cid)
    assert swarm_state.snapshot(cid, blackboard_dir=bb, opener=_no_conductor)["learningsUsed"] == {}
    retrospective.note_use(cid, role="implementer", agent="parser", given=["L1a2b3c", "L4d5e6f"],
                           structured={"learningsApplied": ["L4d5e6f"]})
    retrospective.note_use(cid, role="reviewer", agent="parser", given=["L1a2b3c"], structured={})
    assert swarm_state.snapshot(cid, blackboard_dir=bb, opener=_no_conductor)["learningsUsed"] == {
        "implementer": {"given": ["L1a2b3c", "L4d5e6f"], "applied": ["L4d5e6f"]},
        "reviewer": {"given": ["L1a2b3c"], "applied": []}}


def test_snapshot_reports_phase_progress_live_agents_and_escalations(monkeypatch, tmp_path):
    from common import blackboard as bbx
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-state"
    _seed_routing_board(cid)
    bbx.post_fact(cid, "monitor", tb.EXCEPTION_KIND, {"item": "circle", "kind": "blocked", "detail": "go vet failed",
                                                     "severity": "warn", "by": "monitor", "resolved": False})
    bbx.post_fact(cid, "implementer:square", "activity", {"item": "square", "toolCalls": 7,
                                                          "tool": "Edit square.go"})
    snap = swarm_state.snapshot(cid, blackboard_dir=bb, opener=_no_conductor)
    assert snap["phase"] == "building (0/2 done)" and snap["progress"] == {"done": 0, "total": 2}
    assert [(a["item"], a["tool"], a["toolCalls"]) for a in snap["activeAgents"]] == [("square", "Edit square.go", 7)]
    assert snap["escalations"][0]["kind"] == "blocked" and snap["constraints"][0]["text"] == "use 3.14 for pi"
    assert "1 agent(s) working: square (Edit square.go)" in snap["summary"] and "1 escalation(s)" in snap["summary"]


def test_an_agent_whose_session_has_ended_or_whose_run_has_finished_is_not_shown_working(monkeypatch, tmp_path):
    import time as _time
    from common import blackboard as bbx
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-ended"
    _seed_routing_board(cid)
    bbx.post_fact(cid, "architect", "activity", {"item": "architect", "toolCalls": 3, "tool": "StructuredOutput"})
    ended = {"run": cid, "item": "architect", "role": "architect", "status": "done", "endedAt": _time.time() + 1}
    live = {"sessions": [ended], "running": [], "steps": [], "roles": []}
    running_wf = {"workflowName": "swarm", "status": "RUNNING", "tasks": []}
    snap = swarm_state.snapshot(cid, blackboard_dir=bb, wf=running_wf, live=live)
    assert snap["activeAgents"] == []
    still = {**ended, "status": "running", "endedAt": None}
    snap = swarm_state.snapshot(cid, blackboard_dir=bb, wf=running_wf,
                                live={**live, "sessions": [ended, still]})
    assert [a["item"] for a in snap["activeAgents"]] == ["architect"]
    snap = swarm_state.snapshot(cid, blackboard_dir=bb, wf={**running_wf, "status": "COMPLETED"}, live={})
    assert snap["activeAgents"] == []


def test_ask_with_no_claude_credential_says_which_credential_is_missing(monkeypatch, tmp_path, no_claude_credential):
    """Asking a finished run's question with only a Claude Code login returned the SDK's ``TypeError: Could not
    resolve authentication method``; the answer names what to set instead, as a 503 (nothing upstream was called),
    before the board is read."""
    import json as _json
    import app as console
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-ask-nocred"
    _seed_routing_board(cid)
    monkeypatch.setattr(swarm_state, "snapshot", lambda *a, **k: pytest.fail("the board was read for no answer"))
    body = _json.dumps({"run": cid, "question": "how did it go?"}).encode()
    status, _, raw = console.handle_post("/api/ask", body, bb, headers={"Authorization": "Bearer test-token"})
    got = _json.loads(raw)
    assert status == 503 and got["ok"] is False
    assert "ANTHROPIC_API_KEY or an Anthropic SDK sign-in" in got["error"] and "TypeError" not in got["error"]


def test_a_message_with_no_claude_credential_still_reaches_the_team_and_says_why_it_was_not_routed(monkeypatch, tmp_path, no_claude_credential):
    bb = _isolate(monkeypatch, tmp_path)
    cid = "run-steer-nocred"
    _seed_routing_board(cid)
    res = steer_message.send(cid, "use the standard library only", author="human:ops@example.com", blackboard_dir=bb)
    assert res["ok"] and res["interpretedBy"] == "fallback"
    assert [(a["action"], a["item"]) for a in res["actions"]] == [("nudge", "team")]
    assert "ANTHROPIC_API_KEY or an Anthropic SDK sign-in" in res["note"]


def test_learning_directory_searches_active_records_across_pages(monkeypatch, tmp_path):
    import json
    from console import app
    from common import blackboard as bb, retrospective

    _isolate(monkeypatch, tmp_path)
    for i in range(28):
        bb.post_fact(retrospective.LEARNINGS_RUN, "test", "learning", {
            "text": f"Lesson {i:02}", "scope": "repo", "key": "catalog",
            "roles": ["verifier"], "run": f"source-{i}", "evidence": "checkout tests"})
    bb.post_fact(retrospective.LEARNINGS_RUN, "test", "learning", {"op": "retract", "text": "Lesson 03"})
    def search(q, page):
        status, _, body = app.handle_get("/api/learnings", {"view": ["library"], "q": [q], "page": [page]})
        return status, json.loads(body)

    status, first = search("VERIFIER catalog", "1")
    assert status == 200 and first["total"] == 27 and len(first["items"]) == 25
    _, last = search("catalog verifier", "2")
    assert len(last["items"]) == 2 and last["pages"] == last["page"] == 2
    assert not ({r["id"] for r in first["items"]} & {r["id"] for r in last["items"]})
    assert search("source-3", "1")[1]["total"] == 0
    assert search("checkout source-27", "3")[1]["items"][0]["text"] == "Lesson 27"
    assert search("", "invalid")[0] == 400
