"""The supervisor (common/supervisor.py, swarm/supervisor.py, docs/SUPERVISOR.md)."""
from __future__ import annotations

import json
import os

import pytest

from common import blackboard as bb, supervisor as sv


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    return tmp_path


def test_settings_are_checked_and_each_save_is_what_the_next_check_reads(board):
    assert sv.config()["enabled"] is False and sv.config()["model"] == "claude-opus-5-5"
    assert sv.save({"enabled": True, "everyMinutes": "1", "model": "claude-sonnet-5-5", "persona": "Chase timelines."}, by="human:a@b")["ok"]
    out = sv.save_preferences({"imessage": "+1 415 555 0101\nana@example.com",
                   "slack": [{"name": "#builds", "url": "https://hooks.slack.com/services/example/xyz"}]}, by="human:a@b")
    assert out["ok"]
    cfg = sv.config()
    assert (cfg["everyMinutes"], cfg["model"], cfg["persona"]) == (1, "claude-sonnet-5-5", "Chase timelines.")
    assert "imessage" not in cfg
    cfg = sv.preferences("human:a@b")
    assert cfg["imessage"] == ["+1 415 555 0101", "ana@example.com"]
    # The page never sees a saved webhook URL; a row sent back without one keeps it.
    assert sv.public(cfg)["slack"] == [{"name": "#builds", "hint": "…le/xyz"}]
    assert sv.save_preferences({"slack": [{"name": "#builds", "url": ""}]}, by="human:a@b")["ok"]
    assert sv.preferences("human:a@b")["slack"][0]["url"].endswith("/xyz")
    assert sv.preferences("human:another")["slack"] == []
    for bad in ({"everyMinutes": 0}, {"everyMinutes": 90}, {"slack": [{"name": "x", "url": "https://evil.example/x"}]},
                {"imessage": "not a number"}, {"model": ""}):
        save = sv.save_preferences if set(bad).issubset(sv.PERSONAL) else sv.save
        assert save(bad, by="human:a@b")["ok"] is False, bad
    assert sv.config()["model"] == "claude-sonnet-5-5"   # nothing saved with a problem


def test_the_schedule_checks_every_n_minutes_from_one_minute_pinned_to_its_worker_and_paused_while_off():
    assert sv.cron(1) == "0 0/1 * ? * *" and sv.cron(15) == "0 0/15 * ? * *" and sv.cron(120) == "0 0 0/2 ? * *"
    with pytest.raises(ValueError):
        sv.cron(0)
    body = sv.schedule_body({**sv.DEFAULTS, "enabled": True, "everyMinutes": 1}, "workstation")
    start = body["startWorkflowRequest"]
    assert body["name"] == sv.SCHEDULE and not body["paused"] and "version" not in start
    assert start == {"name": "supervisor", "input": {}, "correlationId": sv.SCHEDULE, "taskToDomain": {"*": "workstation"}}
    assert sv.schedule_body(sv.DEFAULTS, "")["paused"] and "taskToDomain" not in sv.schedule_body(sv.DEFAULTS, "")["startWorkflowRequest"]


def test_a_run_is_summed_up_with_its_progress_spend_quiet_and_what_is_in_its_way():
    snap = {"status": "RUNNING", "phase": "round 2: building", "progress": {"done": 3, "total": 8},
            "spend": {"usd": 4.234, "ceilingUsd": 20}, "activeAgents": [{"secondsAgo": 40}, {"secondsAgo": 300}],
            "items": [{"id": "api", "state": "blocked", "reason": "needs a database"}, {"id": "ui", "state": "done"}],
            "escalations": [{"item": "api", "kind": "blocked", "detail": "no postgres"}], "recentEvents": ["a", "b"]}
    d = sv.digest(snap, {"workflowId": "r1", "workflowType": "swarm", "title": "A CRM", "startTime": 1_000_000_000_000},
                  1_000_000_000 + 600)
    assert (d["done"], d["total"], d["spendUsd"], d["runningMinutes"], d["agentsWorking"], d["quietSeconds"]) == (3, 8, 4.23, 10.0, 2, 40)
    assert d["blocked"] == ["api: needs a database"] and d["escalations"] == ["api: blocked no postgres"]


def test_stuck_is_told_from_earlier_checks_and_the_same_nudge_is_not_sent_twice_in_half_an_hour():
    checks = [{"data": {"ts": 100, "runs": [{"run": "r1", "done": 3, "total": 8, "verdict": "on_track"}]}},
              {"data": {"ts": 400, "runs": [{"run": "r1", "done": 3, "total": 8, "verdict": "stuck", "nudge": "Unblock api."}]}}]
    prior = sv.history(checks, ["r1", "r2"])
    assert [s["done"] for s in prior["r1"]["seen"]] == [3, 3] and prior["r1"]["lastNudge"] == {"ts": 400, "text": "Unblock api."}
    assert prior["r2"] == {"seen": [], "lastNudge": None}
    answer = {"runs": [{"run": "r1", "verdict": "stuck", "why": "no move", "nudge": "Unblock api."},
                       {"run": "r2", "verdict": "on_track", "why": "fine", "nudge": ""},
                       {"run": "gone", "verdict": "stuck", "why": "", "nudge": "hello"}]}
    live = {"r1": {}, "r2": {}}
    assert sv.nudges(answer, live, prior, 400 + 60) == []                                  # same words, too soon
    assert [n["run"] for n in sv.nudges(answer, live, prior, 400 + sv.NUDGE_AGAIN_S + 1)] == ["r1"]
    changed = {"runs": [{"run": "r1", "verdict": "stuck", "why": "", "nudge": "Split the api item."}]}
    assert [n["text"] for n in sv.nudges(changed, live, prior, 460)] == ["Split the api item."]


def test_only_what_matters_is_news_and_the_digest_comes_on_its_own_schedule():
    prior = {"r1": {"seen": [{"verdict": "on_track"}]}, "r2": {"seen": [{"verdict": "stuck"}]}}
    answer = {"runs": [{"run": "r1", "verdict": "blocked", "why": "waits on a permission"},
                       {"run": "r2", "verdict": "stuck", "why": "still"}, {"run": "r3", "verdict": "on_track", "why": ""}],
              "update": ""}
    lines = sv.notable(answer, [], [{"run": "r9", "title": "Old", "status": "COMPLETED", "verdict": "DELIVERED"}],
                       {"r1": [{"id": "p1", "kind": "network", "target": "pypi.org"}]}, prior, {"r1": "A CRM"})
    assert lines == [{"run": "r1", "title": "A CRM", "text": "Blocked: waits on a permission"},
                     {"run": "r9", "title": "Old", "text": "Ended: COMPLETED (DELIVERED)"},
                     {"run": "r1", "title": "A CRM", "text": "Waiting for a permission: network pypi.org"}
                     ]   # r2 was stuck already; r3 is fine
    assert sv.notable({"runs": [{"run": "r3", "verdict": "on_track"}], "update": ""}, [], [], {}, {}, {}) == []


def test_every_message_is_recorded_sent_or_not(board):
    cfg = {**sv.DEFAULTS, "imessage": ["+14155550101"], "slack": [{"name": "#builds", "url": "https://hooks.slack.com/services/x"}]}
    out = sv.deliver(cfg, "hello", why="test", by="human:owner", imessage=lambda to, t: "", slack=lambda url, t: "Slack answered 404: no_service")
    assert [(m["channel"], m["ok"]) for m in out] == [("imessage", True), ("slack", False)]
    rows = sv.message_history("human:owner")
    assert sv.message_history("human:another") == []
    assert {(r["channel"], r["to"], r["text"], r["why"]) for r in rows} == {("imessage", "+14155550101", "hello", "test"),
                                                                           ("slack", "#builds", "hello", "test")}
    assert next(r for r in rows if r["channel"] == "slack")["error"].startswith("Slack answered 404")


def test_imessage_goes_through_messages_and_slack_through_its_webhook():
    calls = []

    class Res:
        code, stdout, stderr = 0, "", ""
    assert sv.send_imessage("+14155550101", "hi", runner=lambda cmd, check: calls.append(cmd) or Res()) == ""
    assert calls[0][0] == "osascript" and calls[0][-2:] == ["+14155550101", "hi"] and "Messages" in calls[0][2]
    sent = []

    class Resp:
        status = 200

        def read(self):
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    assert sv.send_slack("https://hooks.slack.com/services/x", "hi", opener=lambda req: sent.append(req) or Resp()) == ""
    assert json.loads(sent[0].data) == {"text": "hi"} and sent[0].get_method() == "POST"


def test_the_answer_is_read_from_the_agents_structured_output_or_its_json_result():
    body = {"runs": [{"run": "r1", "verdict": "on_track", "why": "", "nudge": ""}], "update": "", "digest": ""}
    assert sv.parse({"structured": body}) == body
    assert sv.parse({"result": json.dumps(body)}) == body
    assert sv.parse(None) == {} and sv.parse({"result": "I could not decide"}) == {}


# ─────────────────────────────── the two steps ───────────────────────────────
def _fake_conductor(monkeypatch, rows, *, ended=None, other_check=False):
    from swarm import supervisor as task

    def api(method, path, body=None):
        if "/workflow/search" in path:
            if "supervisor" in path and "workflowType%20IN%20%28supervisor" in path:
                return {"results": [{"workflowId": "other"}] if other_check else []}
            return {"results": rows}
        if path.startswith("/workflow/"):
            return (ended or {}).get(path.split("/")[2].split("?")[0], {})
        return {}
    monkeypatch.setattr(task.conductor_config, "api", api)
    return task


class _State:
    @staticmethod
    def snapshot(run):
        return {"status": "RUNNING", "progress": {"done": 2, "total": 5}, "spend": {"usd": 1, "ceilingUsd": 10}}


def test_a_check_with_the_supervisor_off_or_another_check_going_does_nothing(board, monkeypatch):
    task = _fake_conductor(monkeypatch, [])
    assert task.gather("me", False)["reason"] == "the supervisor is off"
    sv.save({"enabled": True}, by="human:a@b")
    task = _fake_conductor(monkeypatch, [], other_check=True)
    assert task.gather("me", False)["reason"] == "the previous check is still going"
    assert task.act({"skip": "yes", "reason": "x"}, None) == {"summary": {"skipped": "x"}, "notify": "no"}
    assert bb.read_facts(sv.RUN, kind=sv.CHECK_KIND) == []


def test_no_runs_means_no_personal_digest(board, monkeypatch):
    sv.save({"enabled": True}, by="human:a@b")
    sv.save_preferences({"digestEveryMinutes": 60, "imessage": "+14155550101"}, by="human:a@b")
    task = _fake_conductor(monkeypatch, [])
    monkeypatch.setattr(task, "_swarm_state", lambda: _State)
    monkeypatch.setattr(task, "_scratch", lambda: str(board))
    g = task.gather("me", False, now=10_000)
    assert g["callModel"] == "no"
    assert task.act(g, None, now=10_000)["notify"] == "no"


def test_a_check_nudges_a_stuck_run_once_and_tells_people_and_a_run_on_track_hears_nothing(board, monkeypatch):
    from common import team_board
    sv.save({"enabled": True}, by="human:a@b")
    sv.save_preferences({"digestEveryMinutes": 0, "slack": [{"name": "#b", "url": "https://hooks.slack.com/services/x"}]},
            by="human:a@b")
    bb.post_fact("r1", "human:a@b", "launched", {})
    rows = [{"workflowId": "r1", "workflowType": "swarm", "status": "RUNNING", "input": {"description": "A CRM"}},
            {"workflowId": "r2", "workflowType": "qa", "status": "RUNNING", "input": {}},
            {"workflowId": "child", "workflowType": "swarm", "parentWorkflowId": "r1", "status": "RUNNING"}]
    task = _fake_conductor(monkeypatch, rows)
    monkeypatch.setattr(task, "_swarm_state", lambda: _State)
    monkeypatch.setattr(task, "_scratch", lambda: str(board))
    monkeypatch.setattr(task, "_title", lambda row: {"r1": "A CRM", "r2": "QA of x"}.get(row["workflowId"], ""))
    g = task.gather("me", False, now=1000)
    assert [r["run"] for r in g["runs"]] == ["r1", "r2"] and g["callModel"] == "yes"
    assert '"run": "r1"' in g["promptContext"]["runs"] and g["model"] == "claude-opus-5-5"
    judged = {"structured": {"runs": [{"run": "r1", "verdict": "stuck", "why": "3 checks at 2/5", "nudge": "Split item api."},
                                      {"run": "r2", "verdict": "on_track", "why": "testing", "nudge": ""}],
                             "update": "", "digest": ""}, "costUsd": 0.12}
    sent = []
    out = task.act(g, judged, now=1000)
    task.send_notices(out["notices"], {"notice_0": {"result": "Your team was nudged."}}, "check1",
                      deliver=lambda cfg, text, **kw: sent.append((kw['by'], text)) or [{"ok": True}])
    assert out["nudged"] == 1
    directives = [f["data"] for f in bb.read_facts("r1", kind=team_board.DIRECTIVE_KIND)]
    assert [(d["by"], d["target"], d["text"], d["urgency"]) for d in directives] == [
        (sv.AUTHOR, "team", "Split item api.", "advisory")]
    assert bb.read_facts("r2", kind=team_board.DIRECTIVE_KIND) == []
    assert sent == [("human:a@b", "A CRM\nYour team was nudged.")]
    check = bb.read_facts(sv.RUN, kind=sv.CHECK_KIND)[-1]["data"]
    assert [(r["run"], r["verdict"], r["nudge"]) for r in check["runs"]] == [("r1", "stuck", "Split item api."), ("r2", "on_track", "")]
    assert check["costUsd"] == 0.12
    # The next check, a minute later, with the same answer: no second nudge, no second message.
    sent.clear()
    assert task.act(g, judged, now=1060)["notify"] == "no"
    assert len(bb.read_facts("r1", kind=team_board.DIRECTIVE_KIND)) == 1 and sent == []


def test_notifications_use_the_first_launch_actor_not_the_project_parent_or_followers(board):
    from swarm import supervisor as task
    for run, owner in (("first", "ana"), ("sequel", "bob")):
        author = f"human:{owner}"
        bb.post_fact(run, author, "launched", {"continues": "first", "by": "human:someone-else"})
        bb.post_fact(run, "human:another", "launched", {})
        assert sv.save_preferences({"instructions": owner, "imessage": f"{owner}@example.org"}, author)["ok"]
    bb.post_fact(sv.RUN, "human:another", sv.CONFIG_KIND, {"imessage": ["legacy@example.org"]})
    runs = {rid: {"title": rid, "status": "RUNNING"} for rid in ("first", "unknown")}
    plan = task.plan_notices(runs, [{"run": "sequel", "status": "COMPLETED"}], {}, {}, [], {},
                             [{"run": "", "text": "factory-wide"}, {"run": "sequel", "text": "ended"}], 10_000)
    assert [row["run"] for row in plan["notices"].values()] == ["first", "sequel"]
    assert [entry["messages"][0]["message"].split(": ")[-1] for entry in plan["inputs"].values()] == ["ana", "bob"]
    assert "@example.org" not in json.dumps(plan) and "factory-wide" not in json.dumps(plan)
    receipts = []
    def capture(cfg, text, **kwargs):
        return sv.deliver(cfg, text, **kwargs, imessage=lambda to, body: receipts.append((to, body)) or "")
    stats = task.send_notices(plan["notices"], {"notice_0": {"result": "Progress"}}, "id", deliver=capture)
    assert stats == {"sent": 2, "failed": 0, "usedFactsWithoutModel": 1}
    assert receipts == [("ana@example.org", "first\nProgress"), ("bob@example.org", "sequel\nCOMPLETED")]
    assert task.send_notices(plan["notices"], {}, "id", deliver=capture)["sent"] == 0
    assert [msg["run"] for msg in sv.message_history("human:ana")] == ["first"]


def test_the_supervisor_workflow_waits_for_nobody_and_runs_its_model_only_when_there_is_something_to_judge():
    path = os.path.join(os.path.dirname(__file__), "..", "workflows", "supervisor.json")
    wf = json.load(open(path))
    assert wf["version"] == 1 and all(t["type"] != "WAIT" for t in wf["tasks"])
    gate = next(t for t in wf["tasks"] if t["type"] == "SWITCH")
    judge = next(t for t in gate["decisionCases"]["yes"] if t["name"] == "coding_agent")
    assert gate["inputParameters"]["callModel"] == "${gather.output.callModel}"
    assert judge["inputParameters"]["model"] == "${gather.output.model}"   # the model of the moment, every check
    assert judge["inputParameters"]["templateKey"] == "supervisor" and judge["optional"] is True
    assert judge["inputParameters"]["modelResolution"] == "${model_policy.output}"


def test_a_session_running_a_long_command_counts_as_working_not_stuck():
    """Run face0016's sessions took three to five minutes a command; the board's two-minute activity window had the
    supervisor call the run blocked, "no agent working", while two sessions worked (2026-12-03)."""
    live = {"sessions": [{"item": "j5", "role": "implementer", "seconds": 2760, "status": "running", "model": "gpt"},
                         {"item": "x", "role": "reviewer", "seconds": 120, "status": "done"}]}
    d = sv.digest({"status": "RUNNING", "activeAgents": []}, {"workflowId": "r"}, 0, live=live)
    assert d["agentsWorking"] == 1 and d["sessionsRunning"] == [{"item": "j5", "role": "implementer", "minutes": 46.0, "model": "gpt"}]


def test_the_supervisor_stops_a_session_far_past_its_runs_norm_with_what_to_do_instead(board, monkeypatch):
    """Run face0176's fidelity-gate ran three attempts over 25 minutes while the supervisor could only nudge."""
    from common import team_board
    live = {"sessions": [{"item": "fidelity-gate", "role": "implementer", "seconds": 1800, "status": "running"}]
            + [{"item": f"i{n}", "role": "implementer", "seconds": 600, "status": "done"} for n in range(4)]}
    d = sv.digest({"items": [{"id": "fidelity-gate", "state": "in_progress", "attempt": 3}]}, {"workflowId": "r1"}, 0, live=live)
    assert d["typicalSessionMinutes"] == {"implementer": 10.0} and d["sessionsRunning"][0]["attempt"] == 3
    answer = {"runs": [{"run": "r1", "verdict": "stuck", "why": "x", "nudge": "",
                        "stop": [{"item": "fidelity-gate", "why": "30 min, attempt 3", "instead": "split it"},
                                 {"item": "not-running", "why": "x", "instead": "y"}]}]}
    got = sv.stops(answer, {"r1": d}, [], 1000)
    assert [(x["item"], x["instead"]) for x in got] == [("fidelity-gate", "split it")]   # only a session running now
    assert sv.stops(answer, {"r1": d}, [{"run": "r1", "item": "fidelity-gate", "ts": 900}], 1000) == []   # not twice in 30 min
    sv.save({"enabled": True}, by="human:a@b")
    from swarm import supervisor as task
    monkeypatch.setattr(task, "_ended_since", lambda checks, live: [])
    out = task.act({"skip": "no", "runs": [{**d, "title": "CI"}]}, {"structured": answer}, now=1000)
    assert out["stopped"] == 1
    directive = [f["data"] for f in bb.read_facts("r1", kind=team_board.DIRECTIVE_KIND)][-1]
    assert (directive["target"], directive["urgency"]) == ("fidelity-gate", "blocking") and "split it" in directive["text"]
