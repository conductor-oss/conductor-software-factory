"""Hill climbing over the model ladder (common/rung_policy) and its wiring into the team.

The user's ask (2026-11-11): sub-agents have well-scoped work, so they should not always run the
biggest model at the highest thinking; they climb when they get stuck and the system adapts. Run
a87e9ddb ran 32 sessions on Opus at high effort because a harness fault looked like a stuck agent.
"""

from __future__ import annotations

import pytest

from common import rung_policy as rp


def _row(rung, ok, ts, cause=""):
    return {"rung": rung, "ok": ok, "ts": ts, "cause": cause}


def test_first_item_of_a_kind_starts_on_the_cheapest_rung():
    assert rp.choose_start([], top=2)[0] == 0


def test_a_failing_top_rung_never_pins_a_kind_to_it():
    """Fix build 9159e0bc started all 35 items on Opus at high effort: "rung 2 failed and none has worked yet"."""
    rows = [_row(0, False, 1), _row(0, False, 2), _row(0, True, 3), _row(1, False, 4), _row(1, False, 5),
            _row(1, True, 6)] + [_row(2, False, 10 + n) for n in range(6)]
    rung, why = rp.choose_start(rows, top=2)
    assert rung == 0 and "lowest expected cost per finished item" in why


def test_a_stronger_rung_that_clearly_wins_more_is_worth_its_price():
    rows = ([_row(0, n % 5 == 0, n) for n in range(10)] + [_row(1, n == 0, 10 + n) for n in range(5)]
            + [_row(2, True, 20 + n) for n in range(8)])
    assert rp.choose_start(rows, top=2)[0] == 2           # rung 0 at 20% costs more per success than rung 2 at 90%


def test_a_cheaper_rung_barely_tried_is_tried_before_trusting_the_estimate():
    rows = [_row(1, True, n) for n in range(5)] + [_row(0, False, 9)]
    rung, why = rp.choose_start(rows, top=2)
    assert rung == 0 and "too few to judge" in why


def test_only_the_recent_record_of_a_rung_counts():
    rows = [_row(0, False, n) for n in range(30)] + [_row(0, True, 100 + n) for n in range(rp.WINDOW)]
    assert rp.choose_start(rows, top=2)[0] == 0


def test_outcomes_are_shared_by_every_run_of_one_repository(tmp_path, monkeypatch, tmp_git_repo):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    wt = str(tmp_path / "run-1")
    git.git(str(tmp_git_repo), "worktree", "add", "-b", "run-1", wt)
    key = rp.repo_key(wt)
    assert key == rp.repo_key(str(tmp_git_repo))
    rp.record(key, role="code", kind="module", rung=1, ok=True, item="parser", run="r1")
    assert rp.start_rung(key, role="code", kind="module", top=2)[0] == 0
    assert rp.start_rung(key, role="code", kind="scaffold", top=2)[0] == 0
    for n in range(3):  # one failure is no evidence; a record of them is
        rp.record(key, role="code", kind="module", rung=0, ok=False, cause="review_rounds_exhausted", item=f"lexer{n}",
                  run="r2")
    assert rp.start_rung(key, role="code", kind="module", top=2)[0] == 1


# The swarm's adaptive loop (2026-11-16): a build item its review does not accept climbs a rung at once, inside
# its round; the implementer's rung never starts below what history shows works; a reviewer whose accepted
# item comes back under a new id learns from it.

_LADDER = {"roles": {"code": {"tiers": [{"model": "s", "effort": "medium"}, {"model": "s", "effort": "high"},
                                        {"model": "o", "effort": "high"}]}}}


def _release(fake_task_input, work, item, *, rung, status="success", accepted=False, notes="the PING reply is wrong"):
    from swarm.tasks import swarm_item_release
    return swarm_item_release(fake_task_input(
        item=item, round=1, runId="run-climb", workdir=work, rung=rung, maxRung=2, reviewRung=0,
        work={"status": status, "error": "stream broke" if status != "success" else None,
              "structured": {"summary": "built", "done": True, "files": ["a.go"]} if status == "success" else None},
        review={"status": "success", "structured": {"accepted": accepted, "notes": notes, "fixed": []}})).output_data


def test_a_rejected_build_item_climbs_a_rung_at_once_and_stops_after_one_rework(tmp_path, monkeypatch, fake_task_input):
    """Reworked once in its round, then the lead's review decides: two reworks made run 9ba7a2cf's items take three
    build sessions each, the third on the slowest model (2026-12-03)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, team_board
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    item = {"id": "ping", "title": "PING", "brief": "reply PONG", "kind": "api", "rung": 0, "dependsOn": []}
    first = _release(fake_task_input, work, item, rung=0)
    assert first["again"] is True   # the item's own loop (swarm_item.json `attempts`) runs again with `next`
    assert first["next"]["rung"] == 1 and first["next"]["attempt"] == 2
    assert "the PING reply is wrong" in first["next"]["brief"]
    assert team_board.fold_board("run-climb")["items"]["ping"]["state"] == team_board.IN_PROGRESS
    last = _release(fake_task_input, work, first["next"], rung=1)
    assert last["again"] is False  # the round review has it
    assert team_board.fold_board("run-climb")["items"]["ping"]["state"] == team_board.REOPENED


def test_a_session_that_never_ran_retries_on_the_same_rung(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    item = {"id": "ping", "title": "PING", "brief": "b", "kind": "api", "rung": 1, "dependsOn": []}
    out = _release(fake_task_input, work, item, rung=1, status="sdk_error")
    assert out["again"] is True and out["next"]["rung"] == 1 and "agent_unavailable" in out["next"]["brief"]


def test_the_implementer_starts_no_lower_than_history_shows_works(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    from swarm.tasks import swarm_item_prep
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    key = rp.repo_key(work)
    for _ in range(3):
        rp.record(key, role="code", kind="api", rung=0, ok=False, cause="not_accepted")
        rp.record(key, role="code", kind="ui", rung=0, ok=False, cause="agent_unavailable")  # not the agent's
    item = {"id": "ping", "title": "PING", "brief": "b", "kind": "api", "rung": 0, "dependsOn": []}
    out = swarm_item_prep(fake_task_input(item=item, round=1, runId="r", workdir=work, repoPath=work,
                                          modelResolution=_LADDER)).output_data
    assert out["rung"] == 1 and "raised from the architect's rung 0" in out["rungReason"]
    ui = swarm_item_prep(fake_task_input(item={**item, "kind": "ui"}, round=1, runId="r", workdir=work, repoPath=work,
                                         modelResolution=_LADDER)).output_data
    assert ui["rung"] == 0
    high = swarm_item_prep(fake_task_input(item={**item, "rung": 2}, round=1, runId="r", workdir=work, repoPath=work,
                                           modelResolution=_LADDER)).output_data
    assert high["rung"] == 2  # the architect may start it higher


def test_a_reviewer_whose_accepted_item_is_replaced_learns_it_missed(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, git
    from swarm.tasks import REPORT_KIND, swarm_round
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    for iid in ("ping", "echo"):
        bb.post_fact("run-rv", "harness", REPORT_KIND, {"round": 1, "item": iid, "kind": "api", "rung": 0,
                                                        "reviewRung": 0, "accepted": True, "reviewAccepted": True,
                                                        "done": True})
    swarm_round(fake_task_input(runId="run-rv", round=1, workdir=work, repoPath=work, allGreen=False,
                                roundReviewRung=0,
                                evaluation={"structured": {"delivered": False, "assessment": "PING is wrong",
                                                           "items": [{"id": "fix-ping", "title": "t", "brief": "b",
                                                                      "kind": "api", "rung": 1, "dependsOn": [],
                                                                      "replaces": ["ping"]}]}}))
    rows = {r["item"]: r["ok"] for r in rp.history(rp.repo_key(work), role="review", kind="api")}
    assert rows == {"ping": False, "echo": True}


def test_an_item_its_agent_did_not_finish_is_reworked_even_when_its_review_accepted(tmp_path, monkeypatch,
                                                                                    fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    from swarm.tasks import swarm_item_release
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    item = {"id": "render", "title": "render", "brief": "b", "kind": "report", "rung": 0, "dependsOn": []}

    def release(structured):
        return swarm_item_release(fake_task_input(
            item=item, round=1, runId="run-nd", workdir=work, rung=0, maxRung=2, reviewRung=0,
            work={"status": "success", "structured": structured},
            review={"status": "success", "structured": {"accepted": True, "notes": "reads fine", "fixed": []}})).output_data

    out = release({"summary": "wrote render.py", "done": False, "files": ["render.py"],
                   "blockers": ["fonts.py is not on disk yet"]})
    assert out["accepted"] is False and out["again"] is True
    assert out["next"]["rung"] == 1 and "fonts.py is not on disk yet" in out["next"]["brief"]
    # Refused by the sandbox: an approver decides; no rework and no climb.
    held = release({"summary": "fonts not vendored", "done": False, "files": [],
                    "permissions": [{"kind": "network", "target": "github.com", "why": "DejaVu fonts"}]})
    assert held["accepted"] is False and held["again"] is False


def test_an_item_waiting_on_a_sibling_is_reworked_on_the_same_rung_and_told_to_build_against_the_contract(
        tmp_path, monkeypatch, fake_task_input):
    """Run bf3f5879: four of five climbs were agents waiting on a sibling's code, and the stronger rung did nothing the
    landed sibling did not. Such a miss is not the agent's: no climb, and the ladder does not count it. Nothing waits
    for the sibling to land any more (no hold, no wake): the item's loop runs again at once, told to build against the
    contract and read the sibling's work as it lands in the shared tree."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, git, team_board
    from swarm.tasks import REPORT_KIND, swarm_dispatch, swarm_item_release
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-wait"
    items = [{"id": i, "title": i, "brief": i, "kind": "api", "rung": 0, "dependsOn": []}
             for i in ("core-server", "pubsub-cmds")]
    swarm_dispatch(fake_task_input(items=items, round=1, runId=run, workdir=work, maxWidth=10))
    waiting = swarm_item_release(fake_task_input(
        item=items[1], round=1, runId=run, workdir=work, rung=1, maxRung=2, reviewRung=0,
        work={"status": "success", "structured": {
            "summary": "pubsub.go written", "done": False, "files": ["pubsub.go"],
            "blockers": ["internal/server does not compile until core-server lands NotifyKey"]}},
        review={"status": "success", "structured": {"accepted": True, "notes": "n", "fixed": []}})).output_data
    assert waiting["accepted"] is False and waiting["again"] is True
    assert waiting["next"]["rung"] == 1 and waiting["next"]["attempt"] == 2          # no climb
    assert "waits for core-server: build against their contract" in waiting["next"]["brief"]
    assert team_board.fold_board(run)["items"]["pubsub-cmds"]["state"] == team_board.IN_PROGRESS   # never blocked
    first = [d["data"] for d in bb.read_facts(run, kind=REPORT_KIND) if d["data"]["item"] == "pubsub-cmds"][0]
    assert first["cause"] == "waiting"  # the ladder does not count it against rung 1


def test_an_item_never_waits_on_an_item_that_depends_on_it_in_the_rounds_graph(tmp_path, monkeypatch, fake_task_input):
    """Run 71e837ff held json-api-core "waiting for json-api-routes to land" while json-api-routes waited for
    json-api-core; neither was built in round 1. Naming its own dependent is the agent's miss: an ordinary retry a
    rung up."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    from swarm.tasks import swarm_dispatch, swarm_item_release
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-cycle"
    items = [{"id": "json-api-core", "title": "c", "brief": "c", "kind": "api", "rung": 0, "dependsOn": []},
             {"id": "json-api-routes", "title": "r", "brief": "r", "kind": "api", "rung": 0,
              "dependsOn": ["json-api-core"]}]
    swarm_dispatch(fake_task_input(items=items, round=1, runId=run, workdir=work, maxWidth=10))
    out = swarm_item_release(fake_task_input(
        item=items[0], round=1, runId=run, workdir=work, rung=0, maxRung=2, reviewRung=0,
        work={"status": "success", "structured": {"summary": "s", "done": False, "files": [],
                                                  "blockers": ["waiting for json-api-routes to land"]}},
        review={"status": "success", "structured": {"accepted": True, "notes": "n", "fixed": []}})).output_data
    assert out["again"] is True and out["next"]["rung"] == 1
    assert "waits for" not in out["next"]["brief"]


def test_an_item_that_keeps_saying_it_waits_on_a_sibling_gets_at_most_its_waits_and_its_one_rework_then_is_reopened(
        tmp_path, monkeypatch, fake_task_input):
    """With the hold and wake gone, waiting attempts were never counted: an item whose agent kept naming an unaccepted
    sibling looped in its own swarm_item, a paid session each time, until the budget ran out (attempt 7 in six
    releases, 2026-12-03). It gets MAX_ITEM_WAITS waiting attempts beside its one rework, then the round's review has
    it."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, team_board
    from swarm.tasks import MAX_ITEM_REWORKS, MAX_ITEM_WAITS, swarm_dispatch, swarm_item_release
    work = str(tmp_path / "clone")
    git.ensure_ready(work)

    def loop(run, first_rejected):
        items = [{"id": i, "title": i, "brief": i, "kind": "api", "rung": 0, "dependsOn": []}
                 for i in ("core-server", "pubsub-cmds")]
        swarm_dispatch(fake_task_input(items=items, round=1, runId=run, workdir=work, maxWidth=10))
        it, agains = items[1], []
        for n in range(MAX_ITEM_WAITS + MAX_ITEM_REWORKS + 3):
            plain = first_rejected and n == 0
            s = ({"summary": "s", "done": True, "files": ["pubsub.go"]} if plain else
                 {"summary": "s", "done": False, "files": [], "blockers": ["needs core-server's NotifyKey"]})
            out = swarm_item_release(fake_task_input(
                item=it, round=1, runId=run, workdir=work, rung=1, maxRung=2, reviewRung=0,
                work={"status": "success", "structured": s},
                review={"status": "success", "structured": {"accepted": not plain, "notes": "n", "fixed": []}})).output_data
            agains.append(out["again"])
            if not out["again"]:
                break
            it = out["next"]
        return agains

    assert loop("run-waits", False) == [True] * MAX_ITEM_WAITS + [False]
    assert team_board.fold_board("run-waits")["items"]["pubsub-cmds"]["state"] == team_board.REOPENED
    assert loop("run-waits-and-rework", True) == [True] * (MAX_ITEM_REWORKS + MAX_ITEM_WAITS) + [False]
    assert team_board.fold_board("run-waits-and-rework")["items"]["pubsub-cmds"]["state"] == team_board.REOPENED
