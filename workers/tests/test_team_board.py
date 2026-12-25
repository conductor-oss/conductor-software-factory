"""Phase 2 construction read model: the tracking / learning / review boards folded from the log.

These cover the pure fold + standup/sizing/termination logic in ``common/team_board.py`` — the part
that turns append-only facts into a team's shared kanban. The thin ``@worker_task`` wrappers over
this module (the team cycle) have their own workflow-shape tests in ``test_team_cycle.py``.
"""

from common import team_board as tb


def _isolate_board(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))


# ─────────────────────────── fold: latest state per item wins ──────────────────
def test_fold_tracks_latest_state_and_durable_fields(monkeypatch, tmp_path):
    _isolate_board(monkeypatch, tmp_path)
    cid = "run-fold"
    tb.post_item(cid, "lead", {"id": "a", "title": "Add A", "files": ["x.py"],
                               "dependsOn": [], "priority": 5})
    tb.post_item(cid, "lead", {"id": "b", "title": "Add B", "dependsOn": ["a"]})
    tb.set_state(cid, "lead", "a", tb.READY)
    tb.set_state(cid, "impl-1", "a", tb.IN_PROGRESS, assignee="impl-1", attempt=1)
    tb.set_state(cid, "impl-1", "a", tb.DONE)

    board = tb.fold_board(cid)
    items = board["items"]
    assert items["a"]["state"] == tb.DONE and items["a"]["assignee"] == "impl-1"
    assert items["a"]["attempt"] == 1 and items["a"]["files"] == ["x.py"] and items["a"]["priority"] == 5
    # b never transitioned -> backlog, durable deps preserved.
    assert items["b"]["state"] == tb.BACKLOG and items["b"]["dependsOn"] == ["a"]


# ─────────────────────────── termination: done vs drained ──────────────────────
def test_all_done_and_is_drained_distinguish_green_from_blocked(monkeypatch, tmp_path):
    _isolate_board(monkeypatch, tmp_path)
    cid = "run-term"
    tb.post_item(cid, "lead", {"id": "a"})
    tb.post_item(cid, "lead", {"id": "b"})
    tb.set_state(cid, "i", "a", tb.DONE)
    tb.set_state(cid, "i", "b", tb.IN_PROGRESS)
    items = tb.fold_board(cid)["items"]
    assert not tb.all_done(items) and not tb.is_drained(items)

    tb.set_state(cid, "i", "b", tb.BLOCKED, reason="dependency missing")
    items = tb.fold_board(cid)["items"]
    # Drained (nothing open) but NOT all done -> an honest stop, not convergence.
    assert tb.is_drained(items) and not tb.all_done(items)

    tb.set_state(cid, "i", "b", tb.DONE)
    items = tb.fold_board(cid)["items"]
    assert tb.all_done(items) and tb.is_drained(items)


def test_board_accepts_criteria_written_as_text(monkeypatch, tmp_path):
    """A planner wrote every item's acceptance criteria as one paragraph; the board kept [] for a
    non-list and no team of that run had a frozen acceptance test (run 90e5e3aa). Text is criteria."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import team_board as tb
    from common.shapes import lines
    tb.post_item("run-lines", "lead", {"id": "x", "files": ["a.go"],
                                       "acceptanceCriteria": "- Handlers never panic\n- Each validates its own arity\n",
                                       "reviewCriteria": "one paragraph, with commas"})
    it = tb.fold_board("run-lines")["items"]["x"]
    assert it["acceptanceCriteria"] == ["Handlers never panic", "Each validates its own arity"]
    assert it["reviewCriteria"] == ["one paragraph, with commas"]
    assert lines(["a", " ", "b"]) == ["a", "b"]
    assert lines("1. one\n2) two\n• three\n\n* four") == ["one", "two", "three", "four"]
    assert lines(None) == [] and lines("") == []
