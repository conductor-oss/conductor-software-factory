"""Permission requests (docs/PERMISSIONS.md): agents ask instead of retrying what they are refused; the run's
history, the repository's standing grants and the policy decide what they can; the rest waits for an
approver (a person or an agent) deciding through the API; grants reach the next sessions' sandbox."""
import os
import threading
import time

import pytest

from common import codex, git, permissions


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "home"))
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    return repo


def test_the_policy_allows_the_repositorys_files_never_git_or_outside_and_leaves_the_rest_to_an_approver(board):
    assert permissions.policy("write", "src/a.py", board)[0] == "grant"
    assert permissions.policy("write", ".codex/INSTALL.md", board)[0] == "grant"
    assert permissions.policy("write", ".git/config", board)[0] == "deny"
    assert permissions.policy("write", "../elsewhere.txt", board)[0] == "deny"
    assert permissions.policy("write", ".codex/config.toml", board) is None  # an agent's own sandbox config
    assert permissions.policy("network", "https://pypi.org/simple", board)[0] == "grant"
    assert permissions.policy("network", "api.example.com", board) is None
    assert permissions.policy("decision", "rename the public API", board) is None


def test_requests_are_decided_once_and_a_repository_grant_holds_for_later_runs(board):
    asked = [{"kind": "write", "target": "./src/a.py", "why": "fix"},
             {"kind": "network", "target": "api.example.com", "why": "the client calls it"},
             {"kind": "write", "target": ".git/hooks/x", "why": "a hook"}]
    out = permissions.submit("r1", 1, asked, workdir=board, repo_key="github:o/r")
    assert {d["target"]: d["decision"] for d in out["decided"]} == {"src/a.py": "grant", ".git/hooks/x": "deny"}
    assert [r["target"] for r in out["pending"]] == ["api.example.com"]
    # Asked again next round: nothing new is decided and nothing is asked twice.
    again = permissions.submit("r1", 2, asked, workdir=board, repo_key="github:o/r")
    assert again["decided"] == [] and [r["target"] for r in again["pending"]] == ["api.example.com"]
    assert len(permissions.requests("r1")) == 3
    rid = out["pending"][0]["id"]
    permissions.decide("r1", rid, "grant", by="agent:approver", scope="repository", note="read-only API")
    assert permissions.pending("r1") == []
    with pytest.raises(ValueError, match="already decided"):
        permissions.decide("r1", rid, "deny", by="human:a@b")
    g = permissions.grants("r1")
    assert g["writableRoots"] == ["src/a.py"] and g["allowedDomains"] == ["api.example.com"]
    assert "by agent:approver: read-only API" in g["text"]
    # Another run on the same repository: granted by the standing grant, no approver needed.
    later = permissions.submit("r2", 1, asked[1:2], workdir=board, repo_key="github:o/r")
    assert later["pending"] == [] and later["decided"][0]["by"] == "policy:repository"


def test_the_round_waits_until_an_approver_decides(board, fake_task_input, monkeypatch):
    from swarm import approval
    import common.progress as progress
    monkeypatch.setattr(progress.ProgressReporter, "start", lambda self: self)
    monkeypatch.setattr(progress.ProgressReporter, "stop", lambda self: None)
    monkeypatch.setattr(progress.ProgressReporter, "ended", lambda self: False)
    monkeypatch.setattr(approval, "POLL_S", 0.05)
    evaluation = {"structured": {"permissions": [{"kind": "write", "target": ".codex/config.toml",
                                                  "why": "the project sets its Codex model"}]}}

    def approve_soon():
        for _ in range(100):
            waiting = permissions.pending("run-w")
            if waiting:
                permissions.decide("run-w", waiting[0]["id"], "grant", by="human:a@b", note="ok")
                return
            time.sleep(0.02)
    threading.Thread(target=approve_soon).start()
    res = approval.swarm_permissions(fake_task_input(runId="run-w", round=1, evaluation=evaluation, workdir=board,
                                                     repoPath=board, delivered=False, stop=False))
    out = res.output_data
    assert res.status == "COMPLETED" and out["pending"] == [] and out["writableRoots"] == [".codex/config.toml"]
    done = approval.swarm_permissions(fake_task_input(runId="run-x", round=1, evaluation=evaluation, workdir=board,
                                                      delivered=True))
    assert done.output_data["pending"] == [] and permissions.requests("run-x") == {}  # a delivered run asks nothing


def test_the_wait_ends_when_the_run_is_stopped(board, fake_task_input, monkeypatch):
    """A stopped run cancels the task under the worker and nobody will decide its request. The wait asked only
    the board, so it went on for as long as the worker process lived (task 71de3f7b: 26 hours, holding the
    host awake and its worker generation open)."""
    from swarm import approval
    import common.progress as progress

    class _Api:
        asked = 0

        def get_task(self, task_id):
            _Api.asked += 1
            return type("T", (), {"status": "IN_PROGRESS" if _Api.asked < 3 else "CANCELED"})()

        def update_task(self, result):
            pass
    monkeypatch.setattr(progress, "_api", lambda: _Api())
    monkeypatch.setattr(approval, "POLL_S", 0.01)
    evaluation = {"structured": {"permissions": [{"kind": "write", "target": ".codex/config.toml", "why": "model"}]}}
    res = approval.swarm_permissions(fake_task_input(runId="run-stopped", round=1, evaluation=evaluation,
                                                     workdir=board, repoPath=board, delivered=False, stop=False))
    assert _Api.asked == 3 and len(res.output_data["pending"]) == 1  # returned with the request undecided
    assert len(permissions.pending("run-stopped")) == 1

    def unreachable(self, task_id):
        raise OSError("connection refused")
    monkeypatch.setattr(_Api, "get_task", unreachable)
    assert progress.ProgressReporter(fake_task_input()).ended() is False  # no answer: keep waiting


def test_a_granted_path_opens_the_codex_sandbox_and_git_never_does(board):
    roots = codex.writable_roots(board, [".codex/config.toml", ".git/config", "../out", "docs/x.md"])
    assert roots == [os.path.join(os.path.realpath(board), ".codex"), os.path.join(os.path.realpath(board), "docs/x.md")]


def test_an_agent_approvers_token_writes_as_that_agent_not_as_a_person(tmp_path, monkeypatch):
    from common import actors
    monkeypatch.setenv("SWARM_ACTORS_FILE", str(tmp_path / "actors.json"))
    agent = actors.register("approver@agents.local", "permission-approver", authority="agent")
    person = actors.register("a@b.c", "A")
    assert actors.resolve(agent)["author"] == "agent:permission-approver"
    assert actors.resolve(person)["author"] == "human:a@b.c"
    assert actors.authority_of("agent:permission-approver") == "agent"


def test_a_problem_in_the_harness_is_told_once_and_never_waited_on(board):
    """Run f492707f waited 94 minutes for two requests about the host's device service, "granted" by a person,
    which no grant could fix."""
    from common import team_board
    run = "run-harness"
    asked = [{"kind": "harness", "target": "device service: no Android emulator on its PATH", "why": "every Android job fails"},
             {"kind": "network", "target": "api.example.com", "why": "the app calls it"}]
    out = permissions.submit(run, 2, asked, workdir=board, repo_key=board)
    assert [r["kind"] for r in out["pending"]] == ["network"]  # only what a grant can settle waits
    assert [d["decision"] for d in out["decided"]] == ["noted"]
    notices = team_board.fold_board(run)["exceptions"]
    assert [(n["item"], n["kind"], n["detail"]) for n in notices] == [
        ("device service: no Android emulator on its PATH", "harness", "every Android job fails")]
    permissions.submit(run, 3, asked[:1], workdir=board, repo_key=board)  # asked again next round
    assert len(team_board.fold_board(run)["exceptions"]) == 1 and [r["kind"] for r in permissions.pending(run)] == ["network"]


def test_a_run_out_of_money_with_work_left_asks_for_more_and_carries_on_in_the_same_run_once_it_is_added(
        board, fake_task_input, monkeypatch):
    """Run 506cdf83 spent its $60 in round 6 of 8 with four items unfinished and ended; an ended Conductor run cannot
    take up its round loop again, so the only way on was a new run. Now the round asks, and the run waits for money."""
    from common import budget_gate
    from swarm import approval
    from swarm.tasks import swarm_round
    import common.progress as progress
    monkeypatch.setattr(progress.ProgressReporter, "start", lambda self: self)
    monkeypatch.setattr(progress.ProgressReporter, "stop", lambda self: None)
    monkeypatch.setattr(progress.ProgressReporter, "ended", lambda self: False)
    monkeypatch.setattr(approval, "POLL_S", 0.05)
    run = "run-money"
    budget_gate.record_spend(run, "agent:walker", usd=61.0)
    evaluation = {"structured": {"delivered": False, "assessment": "walkers still fail J02",
                                 "items": [{"id": "walker", "title": "walker", "brief": "pace them"}]}}
    decide = lambda rnd, max_rounds=8: swarm_round(fake_task_input(
        runId=run, round=rnd, maxRounds=max_rounds, ceilingUsd=60, allGreen=False, evaluation=evaluation,
        workdir=board, repoPath=board)).output_data
    out = decide(6)
    assert out["overBudget"] is True and out["stop"] is False and out["askBudget"]
    req = permissions.pending(run)[0]
    assert req["kind"] == "budget" and req["target"] == "spent $61.00 of $60.00" and "by round 6" in req["why"]
    with pytest.raises(ValueError, match="how many dollars"):
        permissions.decide(run, req["id"], "grant", by="human:a@b")

    def add_soon():
        time.sleep(0.1)
        permissions.decide(run, req["id"], "grant", by="human:a@b", scope="repository", add_usd=40)
    threading.Thread(target=add_soon).start()
    waited = approval.swarm_permissions(fake_task_input(runId=run, round=6, workdir=board, repoPath=board,
                                                        delivered=False, stop=False, askBudget=out["askBudget"]))
    assert waited.output_data["stop"] is False and waited.output_data["budget"]["addUsd"] == 40
    assert waited.output_data["budget"]["scope"] == "run"  # money is never granted "for the repository"
    assert permissions.ceiling(run, 60) == 100.0 and "budget" not in permissions.grants(run)["text"]
    # Round 7 has money again: it goes on, and asks nothing.
    assert decide(7)["overBudget"] is False and permissions.pending(run) == []
    # Spent again: a new request (one per ceiling); denied, the permissions step ends the run here.
    budget_gate.record_spend(run, "agent:walker", usd=40.0)
    again = decide(7)
    assert again["askBudget"] and again["askBudget"] != out["askBudget"]
    permissions.decide(run, again["askBudget"], "deny", by="human:a@b")
    ended = approval.swarm_permissions(fake_task_input(runId=run, round=7, workdir=board, repoPath=board,
                                                       delivered=False, stop=False, askBudget=again["askBudget"]))
    assert ended.output_data["stop"] is True
    # The last round with work left and no money: it asks again, never ends INCOMPLETE by itself (round_rules).
    budget_gate.record_spend(run, "agent:walker", usd=10.0)
    last = decide(8)
    assert last["stop"] is False and last["ask"] == "budget" and last["askBudget"]


def test_money_added_before_a_run_runs_out_raises_its_ceiling_at_once_and_settles_a_waiting_request(board):
    """A run could only be given money once it had run out and stopped to ask."""
    from common import budget_gate
    run = "run-early"
    assert permissions.ceiling(run, 60) == 60
    permissions.add_budget(run, 25, by="human:a@b.c", note="the QA round needs more")
    assert permissions.ceiling(run, 60) == 85 and permissions.pending(run) == []
    with pytest.raises(ValueError, match="how many dollars"):
        permissions.add_budget(run, 0, by="human:a@b.c")
    # Out of money and waiting: the same action grants the waiting request, and the run carries on.
    budget_gate.record_spend(run, "agent:x", usd=90.0)
    permissions.ask_budget(run, 3, spent=90.0, limit=85.0, why="four items left", repo_key=board)
    waiting = permissions.pending(run)
    assert [r["kind"] for r in waiting] == ["budget"]
    permissions.add_budget(run, 40, by="human:a@b.c")
    assert permissions.pending(run) == [] and permissions.ceiling(run, 60) == 125


def test_a_run_that_ends_settles_what_the_lead_rules_on_and_leaves_nothing_pending(tmp_path, monkeypatch, fake_task_input):
    """Proof run fe472614 was delivered with an implementer's decision about `.cc/checks.json` still pending: the step
    returned before the lead's policy answered it, and the console showed a request nobody had to answer."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import permissions
    from swarm.approval import swarm_permissions
    run = "run-ending"
    permissions.submit(run, 2, [{"kind": "decision", "target": ".cc/checks.json app-starts covers",
                                 "why": "the covers entry names no scenario"}], workdir=str(tmp_path), repo_key="r")
    # The lead's own file, named as a path and then what in it: settled by the policy, never an approver's.
    assert permissions.pending(run) == [] and permissions._lead_owned("`.cc/checks.json` app-starts covers")
    assert not permissions._lead_owned("src/app.ts line 3")
    # One that reached the board unsettled is settled when the run ends.
    from common import blackboard as bb
    bb.post_fact(run, "implementer:x", permissions.REQUEST_KIND, {"id": "late", "kind": "decision", "target": ".cc/spec/x.tla",
                                                                  "why": "w", "round": 2, "by": "implementer:x", "ts": 1.0})
    swarm_permissions(fake_task_input(runId=run, round=2, delivered="true", stop="true"))
    assert permissions.pending(run) == []
