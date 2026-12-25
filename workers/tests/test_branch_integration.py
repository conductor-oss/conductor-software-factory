"""A repository's unmerged run branches and the integration of one that conflicts (common/git.py). Real git repositories
in a temporary folder; a merge resolved by a team is proven by a live run."""
import json
import os
import subprocess

from common import git


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text if isinstance(text, str) else json.dumps(text))


def _repo(tmp_path):
    """master and two run branches built from the same start, as sample CRM's were: both changed the app and the checks."""
    root = str(tmp_path / "repo")
    os.makedirs(root)
    _git(root, "init", "-q", "-b", "master")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _write(root, "app.js", "line one\n")
    _write(root, ".cc/checks.json", [{"id": "smoke", "command": "node a"}])
    _write(root, "notes.md", "notes\n")
    _git(root, "add", "-A"); _git(root, "commit", "-q", "-m", "start")
    _git(root, "branch", "swarm/line-b-bbbbbbbb")
    _write(root, "app.js", "line one from A\n")
    _write(root, ".cc/checks.json", [{"id": "smoke", "command": "node a"}, {"id": "a-only", "command": "node x"}])
    _git(root, "commit", "-qam", "line A")
    _git(root, "switch", "-q", "swarm/line-b-bbbbbbbb")
    _write(root, "app.js", "line one from B\n")
    _write(root, ".cc/checks.json", [{"id": "smoke", "command": "node b"}, {"id": "b-only", "command": "node y"}])
    _git(root, "commit", "-qam", "line B")
    _git(root, "switch", "-q", "-c", "swarm/line-c-cccccccc", "master")
    _write(root, "notes.md", "notes from C\n")
    _git(root, "commit", "-qam", "line C")
    _git(root, "switch", "-q", "-c", "swarm/b-again-dddddddd", "swarm/line-b-bbbbbbbb")
    _write(root, "more.md", "more\n")
    _git(root, "add", "-A"); _git(root, "commit", "-q", "-m", "b again")
    _git(root, "switch", "-q", "master")
    return root


def test_the_unmerged_run_branches_say_which_merge_cleanly_and_which_another_holds(tmp_path):
    root = _repo(tmp_path)
    got = {b["branch"]: b for b in git.unmerged_branches(root, "master")}
    assert set(got) == {"swarm/line-b-bbbbbbbb", "swarm/line-c-cccccccc", "swarm/b-again-dddddddd"}
    assert got["swarm/line-c-cccccccc"]["clean"] is True
    assert got["swarm/line-b-bbbbbbbb"]["clean"] is False and "app.js" in got["swarm/line-b-bbbbbbbb"]["conflicts"]
    assert got["swarm/line-b-bbbbbbbb"]["containedIn"] == "swarm/b-again-dddddddd"
    assert got["swarm/b-again-dddddddd"]["ahead"] == 2 and got["swarm/b-again-dddddddd"]["behind"] == 1
    assert _git(root, "status", "--porcelain") == ""  # probing touched nothing


def test_an_integration_run_settles_the_harness_files_and_leaves_the_rest_to_its_team(tmp_path):
    root = _repo(tmp_path)
    work = str(tmp_path / "work")
    _git(str(tmp_path), "clone", "-q", "--no-local", root, work)
    _git(work, "config", "user.email", "t@example.com"); _git(work, "config", "user.name", "t")
    m = git.start_merge(work, root, "swarm/b-again-dddddddd")
    assert m["clean"] is False and m["settled"] == [".cc/checks.json"] and m["conflicts"] == ["app.js"]
    checks = {c["id"]: c["command"] for c in json.load(open(os.path.join(work, ".cc/checks.json")))}
    assert checks == {"smoke": "node a", "a-only": "node x", "smoke-merged": "node b", "b-only": "node y"}
    assert any(line.startswith("app.js:") for line in git.conflict_markers(work))
    _write(work, "app.js", "line one from A and B\n")
    assert git.conflict_markers(work) == []
    # The run's commit concludes the merge: both lines are in the result, and it merges into master cleanly.
    _git(work, "add", "-A"); _git(work, "commit", "-q", "--no-verify", "-m", "swarm round 1")
    assert len(_git(work, "log", "-1", "--format=%P").split()) == 2
    assert git.merge_probe(work, "origin/master", "HEAD")[0] is True


def test_a_clean_branch_is_merged_by_the_integration_setup_at_once(tmp_path):
    root = _repo(tmp_path)
    work = str(tmp_path / "work")
    _git(str(tmp_path), "clone", "-q", "--no-local", root, work)
    _git(work, "config", "user.email", "t@example.com"); _git(work, "config", "user.name", "t")
    assert git.start_merge(work, root, "swarm/line-c-cccccccc") == {"branch": "swarm/line-c-cccccccc", "clean": True,
                                                                     "conflicts": [], "settled": []}
    assert open(os.path.join(work, "notes.md")).read() == "notes from C\n"


def test_keeping_one_of_two_competing_lines_takes_none_of_the_others_files(tmp_path):
    """sample CRM: two builds of one step were glued together; keeping one records the other as merged and takes nothing."""
    root = _repo(tmp_path)
    work = str(tmp_path / "work")
    _git(str(tmp_path), "clone", "-q", "--no-local", root, work)
    _git(work, "config", "user.email", "t@example.com"); _git(work, "config", "user.name", "t")
    m = git.start_merge(work, root, "swarm/line-b-bbbbbbbb", keep_ours=True)
    assert m["clean"] and m["keptOurs"] and m["conflicts"] == []
    assert open(os.path.join(work, "app.js")).read() == "line one from A\n" and not os.path.exists(os.path.join(work, "more.md"))
    assert len(_git(work, "log", "-1", "--format=%P").split()) == 2 and git.conflict_markers(work) == []
    _git(root, "fetch", "-q", work, "HEAD:swarm/kept-a-eeeeeeee")
    assert git.merge_probe(root, "master", "swarm/kept-a-eeeeeeee")[0] is True
    # the other line is now inside the result: merging it adds nothing
    assert _git(root, "merge-base", "--is-ancestor", "swarm/line-b-bbbbbbbb", "swarm/kept-a-eeeeeeee") == ""


def test_overlap_counts_the_files_both_lines_changed_leaving_out_the_harness_records(tmp_path):
    root = _repo(tmp_path)
    o = git.changed_overlap(root, "master", "swarm/line-b-bbbbbbbb")
    assert o == {"shared": 1, "base": 1, "branch": 1, "ratio": 1.0}  # app.js; .cc/checks.json left out
    assert git.changed_overlap(root, "master", "swarm/line-c-cccccccc")["ratio"] == 0.0
