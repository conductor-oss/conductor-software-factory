"""Docs deliverables, run retrospectives → learnings, live activity, and run-scoped fork branches."""
import json
import os

import common  # noqa: F401
from common import feedback, git, retrospective as retro, team_board as tb
from common import blackboard as bb

WF = os.path.join(os.path.dirname(__file__), "..", "workflows")


def _relevant(**run):
    """Every learning on a run's lists, the lists in the order a run reads them."""
    return [f for items in retro.lists(**run).values() for f in items]


def _iso(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))


def _repo(tmp_path, name="shared", files=None):
    path = str(tmp_path / name)
    git.ensure_ready(path)
    for rel, text in (files or {"go.mod": "module x\n", "main.go": "package main\n"}).items():
        with open(os.path.join(path, rel), "w") as fh:
            fh.write(text)
    git.git(path, "add", "-A")
    git.git(path, "commit", "-m", "base")
    return path


# ─────────────────────────── (a) documents are a deliverable too ──────────────
def test_deliverable_is_declared_or_inferred_from_files():
    assert tb.deliverable_of({"deliverable": "design", "files": ["x.go"]}) == "docs"
    assert tb.deliverable_of({"deliverable": "code", "files": ["docs/a.md"]}) == "code"
    assert tb.deliverable_of({"files": ["docs/design/architecture.md", "docs/adr/001.md"]}) == "docs"
    assert tb.deliverable_of({"files": ["docs/a.md", "store/store.go"]}) == "code"
    assert tb.deliverable_of({"files": []}) == "code"


# ─────────────────────────── (b) retrospective → learnings ────────────────────
def _learn(scope, key, text, ts_run="r1"):
    bb.post_fact(retro.LEARNINGS_RUN, f"retrospective:{ts_run}", retro.LEARNING_KIND,
                 {"scope": scope, "key": key, "text": text, "evidence": "e", "confidence": "high", "run": ts_run})


def test_learnings_are_scoped_deduplicated_retractable_and_relevant(monkeypatch, tmp_path):
    """What earlier runs recorded reaches a run on the same repo, host, language, or any run (process);
    a duplicate text is read once and a retracted one not at all."""
    _iso(monkeypatch, tmp_path)
    _learn("repo", "git@x:resp-cache", "store tests need -race")
    _learn("environment", "hostA", "go 1.26 at /opt/homebrew/bin/go")
    _learn("language", "go", "Go: standard library only")
    _learn("process", "*", "split command families after the dispatch core")
    _learn("repo", "git@x:resp-cache", "Store tests need -race!")  # the same text, read once
    rel = _relevant(repo="git@x:resp-cache", languages=["go"], host_name="hostA")
    assert [x["scope"] for x in rel] == ["repo", "language", "environment", "process"]
    # Another repo / host / language sees only what applies to it.
    other = _relevant(repo="git@x:other", languages=["java"], host_name="hostB")
    assert [x["text"] for x in other] == ["split command families after the dispatch core"]
    bb.post_fact(retro.LEARNINGS_RUN, "human:ops@example.com", retro.LEARNING_KIND,
                 {"op": "retract", "text": "split command families after the dispatch core"})
    assert _relevant(repo="git@x:other", languages=["java"], host_name="hostB") == []
    assert "[language:go] Go: standard library only" in retro.digest(rel)


# ─────────────────────────── (c) live activity for state on demand ────────────
def test_implementer_posts_a_throttled_activity_heartbeat(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    w = feedback.FeedbackWatcher("run-act", "store", every=1, read=lambda cid: [])
    w.on_tool_call("Edit store/expiry.go")
    w.on_tool_call("Bash go test ./store")  # inside the interval: not posted again
    facts = bb.read_facts("run-act", kind="activity")
    assert len(facts) == 1 and facts[0]["data"] == {"item": "store", "toolCalls": 1, "tool": "Edit store/expiry.go"}
    w._activity_ts -= feedback.FeedbackWatcher.ACTIVITY_INTERVAL_S
    w.on_tool_call("Bash go test ./store")
    assert bb.read_facts("run-act", kind="activity")[-1]["data"]["toolCalls"] == 3


def test_sandboxed_agents_get_a_writable_git_excluded_go_cache(tmp_path):
    from common.coding_agent import TOOL_CACHE_DIR, _tool_cache_env
    main = _repo(tmp_path, "main")
    wt = str(tmp_path / "keys")  # the swarm's private clone of the repository
    git.git(str(tmp_path), "clone", "-q", main, wt)
    env = _tool_cache_env(wt)
    _tool_cache_env(wt)  # idempotent
    assert env["GOCACHE"].startswith(os.path.join(wt, TOOL_CACHE_DIR)) and os.path.isdir(env["GOCACHE"])
    # npm and pip caches too (npm install died on EPERM opening ~/.npm/_cacache from the sandbox, run a8167484).
    assert os.path.isdir(env["npm_config_cache"]) and env["npm_config_cache"].startswith(os.path.join(wt, TOOL_CACHE_DIR))
    assert os.path.isdir(env["PIP_CACHE_DIR"])
    with open(os.path.join(env["GOCACHE"], "blob"), "w") as fh:
        fh.write("x")
    assert git.git(wt, "status", "--porcelain").stdout.strip() == ""
    exclude = git.git(wt, "rev-parse", "--git-path", "info/exclude").stdout.strip()
    path = exclude if os.path.isabs(exclude) else os.path.join(wt, exclude)
    assert open(path).read().count(f"/{TOOL_CACHE_DIR}/") == 1
