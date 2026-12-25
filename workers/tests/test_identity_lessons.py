"""Closure plan WP7 (H16: identity, constraint lifecycle, pushback) and WP8 (H10/H15: real lessons,
retraction, symbol-level decay)."""
import os

import common  # noqa: F401
from common import actors, git, lesson_refs, team_board as tb


def _iso(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))


def test_constraint_lifecycle_lift_supersede_expire():
    ds = [{"id": "1", "text": "keep", "ts": 1.0}, {"id": "2", "text": "lifted", "ts": 1.0},
          {"op": "lift", "lifts": "2", "ts": 2.0}, {"id": "3", "text": "old", "ts": 1.0},
          {"id": "4", "text": "new", "supersedes": "3", "ts": 3.0},
          {"id": "5", "text": "two-wave", "expiresAfterWaves": 2, "ts": 1.0}]
    assert [d["text"] for d in tb.active_directives(ds, wave_ts=[1.5, 2.5])] == ["keep", "new", "two-wave"]
    assert [d["text"] for d in tb.active_directives(ds, wave_ts=[1.5, 2.5, 3.5])] == ["keep", "new"]


def _shared(tmp_path):
    shared = str(tmp_path / "shared")
    git.ensure_ready(shared)
    with open(os.path.join(shared, "svc.py"), "w") as fh:
        fh.write("def handle(x):\n    return x\n")
    git.git(shared, "add", "-A")
    git.git(shared, "commit", "-m", "base")
    return shared, git._current_branch(shared)


def test_a_symbol_ref_is_verified_against_the_file_it_names(tmp_path):
    repo = str(tmp_path)
    with open(os.path.join(repo, "service.py"), "w") as fh:
        fh.write("def dispatch(req):\n    pass\n")
    assert lesson_refs.verify(repo, "service.py::dispatch") and not lesson_refs.verify(repo, "service.py::disp")


