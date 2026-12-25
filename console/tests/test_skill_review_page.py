"""The run page's review skill (workers/common/skill_review.py) and the launch form's skills by role."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "console"))
sys.path.insert(0, str(ROOT / "workers"))

import app as console  # noqa: E402


def test_the_run_page_shows_each_pass_its_rulings_why_it_stopped_and_each_persona(monkeypatch, tmp_path):
    board = str(tmp_path / "bb")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", board)
    from common import blackboard as bb, skill_review
    run = "run-skill-page"
    assert console.skill_review_view(run, blackboard_dir=board) is None
    p1 = skill_review.pass_of(1, [{"skill": "t", "findings": [{"severity": "major", "title": "leak", "file": "A"}]}])
    fid = p1["findings"][0]["id"]
    bb.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 1, "pass": p1, "rulings": {}, "settings": {"threshold": "major", "maxPasses": 3},
                                                          "decision": {"stop": False, "counts": [1], "open": p1["findings"]},
                                                          "reviews": [{"item": "fix", "backendOverride": "runs on Claude",
                                                                       "personas": [{"skill": "t", "personas": [{"persona": "Dale", "findings": []}]}]}]})
    bb.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 2, "pass": skill_review.pass_of(2, [{"skill": "t", "findings": [
        {"severity": "major", "title": "leak", "file": "A"}]}]), "rulings": {fid: {"ruling": "decline", "reason": "by design", "round": 2}},
        "settings": {"threshold": "major", "maxPasses": 3}, "decision": {"stop": True, "reason": "settled", "counts": [1, 0], "open": []},
        "reviews": []})
    v = console.skill_review_view(run, blackboard_dir=board)
    assert [len(p["findings"]) for p in v["passes"]] == [1, 1]
    assert v["passes"][1]["findings"][0]["ruling"]["reason"] == "by design"
    assert v["stopped"] and v["reason"] == "settled" and "ruled on every finding" in v["why"]
    assert v["stoppedRound"] == 2 and v["loopPasses"] == 2
    # A later round's review still applies the skill after the loop stopped: shown, but not counted as a loop pass.
    bb.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 3, "pass": skill_review.pass_of(3, [{"skill": "t", "findings": [
        {"severity": "major", "title": "new", "file": "B"}]}]), "rulings": {}, "settings": {"threshold": "major", "maxPasses": 3},
        "decision": {"stop": True, "reason": "settled", "counts": [], "open": []}, "reviews": []})
    v = console.skill_review_view(run, blackboard_dir=board)
    assert v["stoppedRound"] == 2 and v["loopPasses"] == 2 and len(v["passes"]) == 3
    assert v["reviews"][0]["personas"][0]["personas"][0]["persona"] == "Dale" and v["reviews"][0]["backendOverride"]


def test_the_forms_skills_by_role_go_out_as_the_runs_one_skills_input():
    values, problem = console._merge_role_skills({"skills": "dg", "roleSkills": '{"review": [{"name": "t", "required": true}]}'})
    assert problem == "" and "roleSkills" not in values
    assert json.loads(values["skills"]) == {"*": "dg", "review": [{"name": "t", "required": True}]}
    assert console._merge_role_skills({"skills": "dg"}) == ({"skills": "dg"}, "")
    assert json.loads(console._merge_role_skills({"roleSkills": '{"code": ["x"]}'})[0]["skills"]) == {"code": ["x"]}
    assert "not JSON" in console._merge_role_skills({"roleSkills": "{review"})[1]
    assert "reviewer" in console._merge_role_skills({"roleSkills": '{"reviewer": ["x"]}'})[1]
    from catalog import CATALOG
    for flow in ("swarm", "pr_review"):
        names = [f.name for f in CATALOG[flow].fields]
        assert "skills" in names and "roleSkills" in names, flow


def test_the_launch_form_lists_the_skills_this_machine_has_plugins_and_the_repositorys_own(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTOR_SKILLS", "none")
    monkeypatch.setenv("CONDUCTOR_SKILLS_REVIEW", "conductor-dev:team-review")
    from common import skills
    plugin = tmp_path / "home" / "plugins" / "cache" / "m" / "conductor-dev" / "0.1.0"
    (plugin / "commands").mkdir(parents=True)
    (plugin / "commands" / "team-review.md").write_text("---\ndescription: every persona reviews\n---\nbody\n")
    (tmp_path / "home" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"plugins": {"conductor-dev@m": [{"installPath": str(plugin), "lastUpdated": "2026-12-01"}]}}))
    repo = tmp_path / "repo" / ".claude" / "skills" / "house-style"
    repo.mkdir(parents=True)
    (repo / "SKILL.md").write_text("---\nname: house-style\ndescription: our conventions\n---\n")
    from unittest import mock
    with mock.patch.object(skills, "claude_home", lambda: str(tmp_path / "home")):
        status, _, body = console.handle_get("/api/skills", {"path": [str(tmp_path / "repo")]}, str(tmp_path / "bb"))
        bare = json.loads(console.handle_get("/api/skills", {}, str(tmp_path / "bb"))[2])
    got = json.loads(body)
    assert status == 200
    assert got["defaults"]["*"] == []
    assert got["defaults"]["review"] == ["conductor-dev:team-review"]
    names = {s["name"]: s for s in got["skills"]}
    assert names["conductor-dev:team-review"]["description"] == "every persona reviews"
    assert names["house-style"]["description"] == "our conventions"
    # Without a folder only the machine's own: a repository's skills are that repository's.
    assert "house-style" not in {s["name"] for s in bare["skills"]}
    # A console on another machine asks the run's worker the same question.
    assert "installed_skills" in console.OPS and "installed_skills" in console.READ_OPS
    # A link typed in the folder field is the run's link, whichever machine answers: Conductor's skills are suggested.
    with mock.patch.object(skills, "claude_home", lambda: str(tmp_path / "home")):
        linked = console.installed_skills("https://github.com/conductor-oss/conductor")
    assert linked["suggested"]["repo"] == "conductor-oss/conductor"


def test_personal_skill_defaults_apply_to_each_launch_and_explicit_overrides_win(monkeypatch, tmp_path):
    from common import skills
    me = {"session_actor": {"author": "human:builder"}}
    other = {"session_actor": {"author": "human:reader"}}

    def save(scope, defaults):
        return console.handle_post("/api/me/skills", json.dumps({"workflow": scope, "defaults": defaults}).encode(),
                                   headers=me)[0]

    required = {"name": "review-guide", "required": True, "threshold": "blocking", "maxPasses": 2}
    assert save("*", {"*": "none", "code": ["style"], "review": [required]}) == 200
    assert save("product", {"code": ["product-style"]}) == 200
    assert save("product", {"typo": []}) == 400
    assert json.loads(console.handle_get("/api/me/skills", {}, headers=other)[2])["defaults"] == {}
    assert console.handle_get("/api/me/skills", {})[0] == 401
    sent = []
    def capture(method, path, body=None, **kwargs):
        assert (method, path) == ("POST", "/workflow")
        sent.append(body["input"])
        return 200, "skill-proof"

    monkeypatch.setattr(console, "_conductor", capture)
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    values = {"repoPath": str(tmp_path), "description": "Add a product page", "gcpRegion": "local",
              "gcpProject": "sample"}
    for name in console.LAUNCH_TYPES:
        fields = {"link": "https://github.com/example/demo/pull/8"} if name == "pr_review" else values
        assert console.launch({"workflow": name, "values": fields}, author="human:builder")["ok"]
        plan = sent[-1]["skills"]
        assert skills.for_role(plan, "code")[0] == ["product-style" if name == "product" else "style"]
        assert skills.for_role(plan, "review")[1][0]["maxPasses"] == 2
    for override in ({"review": []}, [], "none"):
        assert console.launch({"workflow": "product", "values": {**values, "skills": override}},
                              author="human:builder")["ok"]
        assert not skills.for_role(sent[-1]["skills"], "review")[1]
    assert save("product", {}) == 200
    assert console._saved_skills("human:builder", "product")["code"] == ["style"]


def test_a_remote_worker_uses_the_callers_saved_selection_and_its_own_repository_skills(monkeypatch, tmp_path):
    from common import skills
    console._save_skill_settings("human:builder", "swarm", {"review": ["my-review"]})
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    monkeypatch.setattr(skills, "suggested", lambda folder, link: {"skills": {"review": ["repo-review"], "code": ["repo-code"]}})
    captured = {}
    def start(method, path, body, **options):
        captured.update(body)
        return 200, "remote-skills-run"

    def on_worker(op, domain, **args):
        assert op == "launch" and domain == "other-machine"
        # The remote machine has its own empty settings store.
        monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "other-machine"))
        return console.run_op(op, args)

    monkeypatch.setattr(console, "_conductor", start)
    monkeypatch.setattr(console, "worker_call", on_worker)
    reply = console.launch({"workflow": "swarm", "worker": "other-machine",
                            "values": {"repoPath": str(tmp_path), "description": "Build an app"}},
                           author="human:builder")
    assert reply["ok"]
    assert captured["taskToDomain"] == {"*": "other-machine"}
    assert json.loads(captured["input"]["skills"]) == {"review": ["my-review"], "code": ["repo-code"]}
