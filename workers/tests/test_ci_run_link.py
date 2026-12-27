"""CI failure -> fix PR (.cc/design.md): a link to a failing GitHub Actions run on a branch with no pull
request starts a run from that branch's tip and ends with a draft pull request against it.

GitHub is faked at the `common.github` boundary (`api_json_retry`, `run_view`, `run_failed_logs`); git runs for real against
a local bare repository, following the patterns in `test_swarm_link.py` (the `remote` fixture, `_commit`,
`_intake`, `_delivered_branch`). `common.linked_context.resolve` is left real so the reused GitHub Actions
path runs through the faked `run_view`/`run_failed_logs`.
"""
from __future__ import annotations

import os

import pytest

from common import git, github, links
from swarm import link

RUN_ID = 1234567890123


# ── the link parser: a new kind "ci_run" ─────────────────────────────────────────────────────────────────
def test_a_run_link_names_the_run_as_a_ci_run_with_the_run_id_as_its_number():
    got = links.parse(f"https://github.com/acme/app/actions/runs/{RUN_ID}")
    assert (got.slug, got.kind, got.number, got.base) == ("acme/app", "ci_run", RUN_ID, "")
    assert got.url == f"https://github.com/acme/app/actions/runs/{RUN_ID}"


def test_a_run_plus_job_link_is_the_same_ci_run_the_job_segment_is_not_stored():
    got = links.parse(f"https://github.com/acme/app/actions/runs/{RUN_ID}/job/555")
    assert (got.slug, got.kind, got.number, got.base) == ("acme/app", "ci_run", RUN_ID, "")


@pytest.mark.parametrize("path", [
    "actions", "actions/runs", "actions/workflows/ci.yml", f"actions/runs/{RUN_ID}/attempts/2",
])
def test_every_other_actions_path_is_refused_as_it_is_today(path):
    with pytest.raises(links.LinkError):
        links.parse(f"https://github.com/acme/app/{path}")


# ── a fake GitHub over a real local "remote" ──────────────────────────────────────────────────────────────
def _commit(repo, name, text):
    with open(os.path.join(repo, name), "w") as fh:
        fh.write(text)
    git.git(repo, "add", "-A")
    git.git(repo, "commit", "-q", "-m", name)
    return git.head(repo)


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """A bare repository standing in for github.com/acme/app: main, and a feature branch with its own tip
    that went red in CI (no pull request open for it)."""
    seed = str(tmp_path / "seed")
    git.ensure_ready(seed)
    git.git(seed, "checkout", "-q", "-B", "main")
    main = _commit(seed, "a.txt", "one")
    git.git(seed, "checkout", "-q", "-b", "feature")
    feature_tip = _commit(seed, "b.txt", "two")
    bare = str(tmp_path / "remote.git")
    git.git(str(tmp_path), "clone", "-q", "--bare", seed, bare)
    git.git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    original_clone = git.clone

    def clone(source, dest):
        original_clone(source, dest)
        git.git(dest, "remote", "set-url", "origin", "https://github.com/acme/app.git")

    monkeypatch.setattr(git, "clone", clone)
    monkeypatch.setattr(github, "clone_url", lambda slug: bare)
    monkeypatch.setattr(github, "api_json_retry", lambda path: _run(pull_requests=[{"number": 15}]))
    monkeypatch.setattr(github, "ensure_git_auth", lambda: True)
    monkeypatch.setattr(github, "repo_info", lambda slug: {"slug": "acme/app", "defaultBranch": "main",
                                                           "canPush": True, "private": False, "cloneUrl": bare})
    monkeypatch.setattr(link.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    return {"bare": bare, "main": main, "featureTip": feature_tip, "tmp": tmp_path}


def _intake(fake_task_input, **inp):
    return link.swarm_intake(fake_task_input(runId="run12345abc", **inp))


def _run(**fields):
    return {"repository": {"full_name": "acme/app"}, "conclusion": "failure", "head_branch": "feature",
            "event": "push", **fields}


@pytest.mark.parametrize("fields,reason", [
    ({"conclusion": "success"}, "not failure"),
    ({"head_branch": ""}, "no head branch"),
    ({"event": "pull_request"}, "no verifiable head"),
    ({"repository": {"full_name": "other/app"}}, "different repository"),
])
def test_intake_refuses_unverified_actions_targets(remote, monkeypatch, fake_task_input, fields, reason):
    monkeypatch.setattr(github, "api_json_retry", lambda path: _run(**fields))
    res = _intake(fake_task_input, link=f"https://github.com/acme/app/actions/runs/{RUN_ID}")
    assert res.status == "FAILED_WITH_TERMINAL_ERROR", res.output_data
    assert reason in str(res.reason_for_incompletion or res.output_data)


@pytest.mark.parametrize("scenario", ["same", "fork", "ambiguous", "moved", "denied", "closed", "wrong_repo"])
def test_actions_link_only_selects_one_verified_open_pr(remote, monkeypatch, fake_task_input, scenario):
    sha = remote["featureTip"]
    source = "fork/app" if scenario == "fork" else "acme/app"
    head = {"sha": sha, "ref": "feature", "repo": {"full_name": source}}
    pulls = [{"number": 5, "head": head}]
    if scenario == "ambiguous":
        pulls.append({"number": 6, "head": head})
    run = _run(event="pull_request", head_repository={"full_name": source}, head_sha=sha,
               pull_requests=[] if scenario == "fork" else pulls)
    monkeypatch.setattr(github, "api_json_retry", lambda path, paginate=False: pulls if paginate else run)
    monkeypatch.setattr(github, "repo_info", lambda repo: {"slug": repo, "canPush": scenario != "denied"})
    monkeypatch.setattr(github, "pr_view", lambda slug, n: {
        "number": n, "title": "Change", "state": "CLOSED" if scenario == "closed" else "OPEN",
        "url": "https://github.com/acme/app/pull/5", "head": "feature", "base": "main",
        "headSha": remote["main"] if scenario == "moved" else sha,
        "headRepo": "other/app" if scenario == "wrong_repo" else source})
    monkeypatch.setattr(github, "pr_comments", lambda slug, n: {})
    monkeypatch.setattr(github, "pr_checks", lambda slug, n: [{"bucket": "fail", "name": "lint"}])
    git.git(remote["bare"], "update-ref", "refs/pull/5/head", sha)
    res = _intake(fake_task_input, link=f"https://github.com/acme/app/actions/runs/{RUN_ID}/job/555")
    if scenario not in ("same", "fork"):
        assert res.status == "FAILED_WITH_TERMINAL_ERROR"
        return
    assert res.status == "COMPLETED", res.output_data
    out = res.output_data
    assert out["target"]["kind"] == "pull" and out["target"]["headRepo"] == source
    assert out["contract"]["request"] == 5 and out["contract"]["requiredCi"] == ["lint"]
    assert out["publish"] == "pr" and out["ciFailed"]


# ── swarm_intake: a red run starts from the branch tip ──────────────────────────────────────────────────
def test_intake_on_a_red_run_starts_from_the_branch_tip_and_names_the_failed_job_and_log_tail(
        remote, monkeypatch, fake_task_input):
    monkeypatch.setattr(github, "run_view", lambda repo, run_id: {
        "conclusion": "failure", "headBranch": "feature", "workflowName": "CI", "displayTitle": "CI",
        "status": "completed", "url": f"https://github.com/acme/app/actions/runs/{run_id}",
        "jobs": [{"name": "unit-tests", "conclusion": "failure", "databaseId": "555"}]})
    monkeypatch.setattr(github, "run_failed_logs",
                        lambda repo, run_id, job_id=None: "AssertionError: expected 2, got 3")
    out = _intake(fake_task_input, link=f"https://github.com/acme/app/actions/runs/{RUN_ID}").output_data
    work = out["repoPath"]
    # Started from the head branch's current tip, not main's.
    assert git.git(work, "rev-parse", out["startFrom"]).stdout.strip() == remote["featureTip"]
    assert out["ciFailed"] is True
    assert out["target"]["kind"] == "ci_run" and out["target"]["base"] == "feature"
    assert out["target"]["number"] == RUN_ID
    assert out["publish"] == "pr"
    text = out["description"]
    assert "unit-tests" in text and "AssertionError: expected 2, got 3" in text
    assert "reproduce" in text.lower() and "deliver no change" in text.lower()


# ── swarm_publish: a draft pull request against the run's branch, no Closes ─────────────────────────────
def _delivered_branch(remote, name="conductor/ci-1234567890123-runabcde", start="feature"):
    work = str(remote["tmp"] / "pub")
    if not os.path.isdir(work):
        git.git(str(remote["tmp"]), "clone", "-q", remote["bare"], work)
    git.git(work, "checkout", "-q", "-B", name, f"origin/{start}")
    head = _commit(work, "fix.txt", "fixed")
    return work, name, head


def test_a_delivered_ci_run_fix_opens_a_draft_pull_request_against_the_runs_branch_with_no_closes(
        remote, monkeypatch, fake_task_input):
    work, branch, head = _delivered_branch(remote)
    made = {}
    monkeypatch.setattr(github, "pr_create", lambda repo, **kw: made.update(kw) or {
        "created": True, "number": 41, "url": "https://github.com/acme/app/pull/41"})
    target = {"slug": "acme/app", "kind": "ci_run", "number": RUN_ID, "base": "feature",
              "url": f"https://github.com/acme/app/actions/runs/{RUN_ID}", "title": "Fix CI failure on feature"}
    res = link.swarm_publish(fake_task_input(target=target, publish="pr", repoPath=work, branch=branch, head=head,
                                             delivered="true", assessment="Fixed the race in the test setup.",
                                             spendUsd=1.0, rounds=1, workdir=work, base=remote["featureTip"]))
    assert res.status == "COMPLETED", res.output_data
    assert git.git(remote["bare"], "rev-parse", branch).stdout.strip() == head
    assert made["draft"] is True and made["base"] == "feature" and made["repo_ref"] == "acme/app"
    assert made["closes"] == 0
    assert f"https://github.com/acme/app/actions/runs/{RUN_ID}" in made["summary"]
    assert "closes" not in made["summary"].lower()
    assert res.output_data["pullRequest"]["number"] == 41
