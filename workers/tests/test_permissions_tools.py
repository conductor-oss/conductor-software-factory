"""A command-line tool the work needs and the host lacks (common/tools.py, permissions kind `tool`)."""
from __future__ import annotations

import pytest

from common import blackboard as bb, permissions, tools


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    monkeypatch.delenv("TOOL_INSTALL", raising=False)
    return tmp_path


def test_the_missing_command_is_read_from_how_agents_say_it():
    assert tools.tool_of("`rg` on PATH for `.cc/checks/conductor-sdk-workers.sh`", "") == "rg"
    assert tools.tool_of("ripgrep (`rg`) availability for `.cc/checks/conductor-sdk-workers.sh`", "") == "rg"
    assert tools.tool_of("jq on PATH", "the check pipes into jq") == "jq"
    assert tools.tool_of("the device service is down", "no simulator answered") == ""
    assert tools.FORMULAS["rg"] == "ripgrep"


def test_a_missing_tool_asked_as_a_harness_problem_waits_for_an_answer_instead_of_being_noted(board, monkeypatch):
    """Run face0016's `rg` request was noted and nothing waited: its check stayed red for rounds (2026-12-03)."""
    monkeypatch.setattr(tools, "on_path", lambda t: "")
    out = permissions.submit("r1", 3, [{"kind": "harness", "target": "`rg` on PATH for `.cc/checks/x.sh`",
                                        "why": "the check's `need rg` requirement fails"}], workdir=".", repo_key="k")
    assert out["decided"] == [] and [(p["kind"], p["target"]) for p in out["pending"]] == [("tool", "rg")]
    assert [p["target"] for p in permissions.pending("r1")] == ["rg"]
    # Asked again in other words, it is the same request: never asked twice.
    again = permissions.submit("r1", 4, [{"kind": "tool", "target": "rg", "why": "x"}], workdir=".", repo_key="k")
    assert len(permissions.pending("r1")) == 1 and again["pending"][0]["id"] == out["pending"][0]["id"]


def test_someone_installing_the_tool_answers_the_request_by_itself(board, monkeypatch):
    where = {"rg": ""}
    monkeypatch.setattr(tools, "on_path", lambda t: where.get(t, ""))
    permissions.submit("r1", 3, [{"kind": "tool", "target": "rg", "why": "a check needs it"}], workdir=".", repo_key="k")
    assert permissions.settle_tools("r1") == [] and permissions.pending("r1")
    where["rg"] = "/opt/homebrew/bin/rg"                       # the person ran brew install ripgrep
    answered = permissions.settle_tools("r1")
    assert answered[0]["decision"] == "answered" and "/opt/homebrew/bin/rg" in answered[0]["note"]
    assert permissions.pending("r1") == []


def test_a_grant_records_one_install_on_the_worker_while_the_executable_is_available(board, monkeypatch):
    from common import team_board
    calls = []
    monkeypatch.setattr(tools, "on_path", lambda t: "/bin/rg" if t in calls else "")
    monkeypatch.setattr(tools, "install", lambda t: calls.append(t) or (True, f"installed {t} with `install ripgrep`"))
    req = permissions.submit("r1", 3, [{"kind": "tool", "target": "rg", "why": "x"}], workdir=".", repo_key="k")["pending"][0]
    permissions.decide("r1", req["id"], "grant", by="human:a@b")
    assert permissions.install_granted("r1")[0]["installed"] is True and calls == ["rg"]
    assert permissions.install_granted("r1") == [] and calls == ["rg"]              # once
    events = [f["data"] for f in bb.read_facts("r1", kind=permissions.INSTALL_KIND)]
    assert [(e["tool"], e["installed"]) for e in events] == [("rg", True)]
    assert not bb.read_facts("r1", kind=team_board.LESSON_KIND)


def test_with_auto_install_a_missing_tool_is_installed_at_once_and_nothing_waits(board, monkeypatch):
    monkeypatch.setenv("TOOL_INSTALL", "auto")
    monkeypatch.setattr(tools, "on_path", lambda t: "")
    monkeypatch.setattr(tools, "install", lambda t: (True, f"installed {t}"))
    out = permissions.submit("r1", 3, [{"kind": "tool", "target": "jq", "why": "x"}], workdir=".", repo_key="k")
    assert out["pending"] == [] and out["decided"][0]["decision"] == "answered" and permissions.pending("r1") == []
    monkeypatch.setattr(tools, "install", lambda t: (False, "no installer for yq on this host"))
    out = permissions.submit("r1", 3, [{"kind": "tool", "target": "yq", "why": "x"}], workdir=".", repo_key="k")
    assert out["pending"][0]["target"] == "yq" and "tried to install it" in out["pending"][0]["why"]   # then a person


def test_install_runs_homebrew_with_the_formula_and_checks_the_path(monkeypatch):
    seen = {"rg": ""}
    monkeypatch.setattr(tools, "on_path", lambda t: seen.get(t, ""))
    monkeypatch.setattr(tools, "install_command", lambda t: ["/opt/homebrew/bin/brew", "install", tools.FORMULAS.get(t, t)])

    class Res:
        code, stdout, stderr = 0, "", ""
    ran = []

    def runner(cmd, check):
        ran.append(cmd)
        seen["rg"] = "/opt/homebrew/bin/rg"
        return Res()
    assert tools.install("rg", runner=runner) == (True, "installed rg with `install ripgrep`: /opt/homebrew/bin/rg")
    assert ran == [["/opt/homebrew/bin/brew", "install", "ripgrep"]]
