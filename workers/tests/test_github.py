"""Unit tests for the ``gh``-backed gitops tasks.

Pins the exact ``gh`` argv built for ``pr_create`` and ``pr_submit_review`` and
asserts that recorded ``gh`` output parses into the expected task output. The
subprocess boundary (``common.github.run``) is mocked — no network, no real
``gh`` — and ``ensure_git_auth`` is stubbed so it makes no ``gh auth`` calls.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from common import github
from common import linked_context
from common import pr_review
from common.exec import RunError, RunResult
from conductor.client.http.models.task_result_status import TaskResultStatus
from gitops.tasks import pr_checkout, pr_create, pr_submit_review


class RecordingRun:
    """Drop-in for ``common.github.run``: records each argv (and any ``--input``
    JSON payload) and returns queued results in order."""

    def __init__(self, *results):
        self.calls: list[dict] = []
        self.envs: list[dict | None] = []  # each call's extra environment, apart so call records compare as before
        self._results: list = list(results)

    def __call__(self, cmd, cwd=None, check=True, env=None):
        payload = None
        body_file = None
        if "--input" in cmd:
            # Capture the payload before the caller unlinks the temp file.
            payload = json.loads(Path(cmd[cmd.index("--input") + 1]).read_text())
        if "--body-file" in cmd:
            body_file = Path(cmd[cmd.index("--body-file") + 1]).read_text()
        self.calls.append({"cmd": list(cmd), "cwd": cwd, "check": check,
                           "payload": payload, "body_file": body_file})
        self.envs.append(env)
        result = self._results.pop(0) if self._results else RunResult("", "", 0)
        if isinstance(result, Exception):
            raise result
        return result


def _patch(monkeypatch, rec: RecordingRun) -> None:
    monkeypatch.setattr("common.github.ensure_git_auth", lambda: True)
    monkeypatch.setattr("common.github.run", rec)


# --- issue_fetch --------------------------------------------------------------

def test_issue_fetch_returns_the_raw_body_untouched_when_it_has_no_links(monkeypatch):
    meta = {"number": 57, "title": "Hello world", "body": "Just build a greeter, no links here.",
            "state": "OPEN", "url": "https://github.com/o/r/issues/57", "labels": []}
    rec = RecordingRun(RunResult(json.dumps(meta), "", 0))
    _patch(monkeypatch, rec)

    out = github.issue_fetch("o/r", 57)

    assert out["body"] == "Just build a greeter, no links here."
    assert out["linkedContext"] == ""
    assert out["linkedReferences"] == []
    assert out["linkCount"] == 0
    assert rec.calls[0]["cmd"][:4] == ["gh", "issue", "view", "57"]


def test_issue_fetch_resolves_a_linked_github_issue_reference(monkeypatch):
    # Confirmed gap: issue_fetch never resolved links inside the issue body,
    # unlike pr_comments (which resolves links found in PR feedback via the
    # same common/linked_context module). An issue can link to another issue,
    # a doc file, or a CI run just as easily as a PR comment can.
    meta = {"number": 57, "title": "Hello world",
            "body": "See background in https://github.com/o/r/issues/12 for context.",
            "state": "OPEN", "url": "https://github.com/o/r/issues/57", "labels": []}
    linked_issue = {"title": "Prior greeter discussion", "body": "We discussed defaulting to World."}
    rec = RecordingRun(
        RunResult(json.dumps(meta), "", 0),
        RunResult(json.dumps(linked_issue), "", 0),
    )
    _patch(monkeypatch, rec)

    out = github.issue_fetch("o/r", 57)

    # The raw body is never mutated by the resolved link.
    assert out["body"] == "See background in https://github.com/o/r/issues/12 for context."
    assert "## Linked context (untrusted external material)" in out["linkedContext"]
    assert "Prior greeter discussion" in out["linkedContext"]
    assert "We discussed defaulting to World." in out["linkedContext"]
    assert out["linkCount"] == 1
    assert out["linkedReferences"][0]["kind"] == "github-issue"
    assert rec.calls[1]["cmd"][:3] == ["gh", "api", "repos/o/r/issues/12"]


# --- pr_create ---------------------------------------------------------------

def test_pr_create_argv_and_parsing(fake_task_input, monkeypatch, load_fixture):
    rec = RecordingRun(RunResult(load_fixture("gh_pr_create_stdout.txt"), "", 0))
    _patch(monkeypatch, rec)

    task = fake_task_input(repoPath="/repo", title="Add retry with backoff",
                           body="Body text", base="main", head="fix/git-push-retry")
    result = pr_create(task)

    call = rec.calls[0]
    assert call["cmd"][:5] == [
        "gh", "pr", "create",
        "--title", "Add retry with backoff",
    ]
    assert call["cmd"][5] == "--body-file"
    assert call["cmd"][7:] == [
        "--base", "main",
        "--head", "fix/git-push-retry",
    ]
    assert call["body_file"] == "## Summary\n\nBody text"
    assert call["cwd"] == "/repo"
    out = result.output_data
    # Number is parsed out of the URL gh prints.
    assert out["number"] == 123
    assert out["url"].endswith("/pull/123")
    assert out["draft"] is False


def test_pr_create_empty_input_still_uses_summary_only_body(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult("https://github.com/o/n/pull/7\n", "", 0))
    _patch(monkeypatch, rec)

    # --fill is intentionally ignored: it could inject repository template sections.
    task = fake_task_input(repoPath="/repo", fill="true", draft="true")
    result = pr_create(task)

    call = rec.calls[0]
    assert call["cmd"][:5] == [
        "gh", "pr", "create", "--title", "Automated change.",
    ]
    assert call["cmd"][5] == "--body-file"
    assert call["cmd"][-1] == "--draft"
    assert call["body_file"] == "## Summary\n\nAutomated change."
    assert result.output_data["number"] == 7
    assert result.output_data["draft"] is True


def test_pr_set_draft_promotes_or_demotes_only_when_needed(monkeypatch):
    promote = RecordingRun(
        RunResult('{"isDraft": true}', "", 0),
        RunResult("", "", 0),
    )
    _patch(monkeypatch, promote)
    assert github.pr_set_draft("/repo", 7, False)["draft"] is False
    assert promote.calls[1]["cmd"] == ["gh", "pr", "ready", "7"]

    demote = RecordingRun(
        RunResult('{"isDraft": false}', "", 0),
        RunResult("", "", 0),
    )
    _patch(monkeypatch, demote)
    assert github.pr_set_draft("/repo", 8, True)["draft"] is True
    assert demote.calls[1]["cmd"] == ["gh", "pr", "ready", "8", "--undo"]


# --- pr_checkout -------------------------------------------------------------

def test_github_pr_checkout_scopes_fork_checkout_to_upstream_pr(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult("", "", 0))
    _patch(monkeypatch, rec)
    monkeypatch.setattr("common.git._current_branch", lambda _: "fix/fork-pr")
    monkeypatch.setattr("common.git.head", lambda _: "abcdef012345")

    out = github.pr_checkout(
        "/contributor-fork", 136, pr_repo="https://github.com/upstream/project.git",
        branch="fix/fork-pr", force=True,
    )

    assert rec.calls[0] == {
        "cmd": ["gh", "pr", "checkout", "136", "--repo", "upstream/project",
                "--branch", "fix/fork-pr", "--force"],
        "cwd": "/contributor-fork", "check": False, "payload": None,
        "body_file": None,
    }
    assert out == {"number": 136, "branch": "fix/fork-pr", "head": "abcdef012345",
                   "fallback": False, "state": ""}


GONE = ("failed to run git: fatal: couldn't find remote ref refs/heads/design/native-workflows\n")


def test_a_pr_whose_head_branch_was_deleted_is_checked_out_from_its_pull_ref(monkeypatch):
    rec = RecordingRun(RunResult("", GONE, 1),
                       RunResult(json.dumps({"state": "MERGED"}), "", 0),
                       RunResult("", "", 0), RunResult("", "", 0))
    _patch(monkeypatch, rec)
    monkeypatch.setattr("common.git._current_branch", lambda _: "pr-1832")
    monkeypatch.setattr("common.git.head", lambda _: "1832abc")

    out = github.pr_checkout("/clone", 1832, pr_repo="conductor-oss/conductor")

    cmds = [c["cmd"] for c in rec.calls]
    assert ["gh", "pr", "view", "1832", "--json", "state", "--repo", "conductor-oss/conductor"] in cmds
    fetch = ["git", "fetch", "https://github.com/conductor-oss/conductor.git", "pull/1832/head"]
    checkout = ["git", "checkout", "-B", "pr-1832", "FETCH_HEAD"]
    assert cmds.index(fetch) < cmds.index(checkout)
    # git translates "couldn't find remote ref": every command whose message is matched runs in English.
    for cmd in (cmds[0], fetch, checkout):
        assert rec.envs[cmds.index(cmd)] == {"LC_ALL": "C"}, cmd
    assert out == {"number": 1832, "branch": "pr-1832", "head": "1832abc",
                   "fallback": True, "state": "MERGED"}


def test_a_failed_pull_ref_fallback_is_a_terminal_error(monkeypatch):
    rec = RecordingRun(RunResult("", GONE, 1),
                       RunResult(json.dumps({"state": "CLOSED"}), "", 0),
                       RunResult("", "fatal: couldn't find remote ref pull/9/head", 128))
    _patch(monkeypatch, rec)

    with pytest.raises(github.PRCheckoutError, match="pull/9/head") as e:
        github.pr_checkout("/clone", 9)
    assert e.value.terminal is True


def test_a_network_failure_while_fetching_the_pull_ref_stays_retryable(monkeypatch):
    rec = RecordingRun(RunResult("", GONE, 1), RunResult(json.dumps({"state": "MERGED"}), "", 0),
                       RunResult("", "fatal: the remote end hung up unexpectedly", 128))
    _patch(monkeypatch, rec)

    with pytest.raises(github.PRCheckoutError) as e:
        github.pr_checkout("/clone", 9, pr_repo="o/r", force=True)
    assert e.value.terminal is False
    assert ["git", "fetch", "https://github.com/o/r.git", "pull/9/head"] in [c["cmd"] for c in rec.calls]


def test_a_deleted_head_branch_with_no_state_from_gh_is_reported_not_open_and_logged(monkeypatch, caplog):
    rec = RecordingRun(RunResult("", GONE, 1), RunResult("", "HTTP 502: Bad Gateway", 1),
                       RunResult("", "", 0), RunResult("", "", 0))
    _patch(monkeypatch, rec)
    monkeypatch.setattr("common.git._current_branch", lambda _: "pr-9")
    monkeypatch.setattr("common.git.head", lambda _: "abc")

    with caplog.at_level("WARNING", logger="gitops.github"):
        out = github.pr_checkout("/clone", 9)

    assert out["state"] == pr_review.STATE_NOT_OPEN
    assert "gh pr view 9 in /clone gave no state (exit 1)" in caplog.text
    assert pr_review.review_event("APPROVE", out["state"])[0] == "COMMENT"


def test_an_unparseable_state_from_gh_is_logged_and_left_empty_on_an_ordinary_checkout(monkeypatch, caplog):
    rec = RecordingRun(RunResult("", "", 0), RunResult("not json", "", 0))
    _patch(monkeypatch, rec)
    monkeypatch.setattr("common.git._current_branch", lambda _: "feature")
    monkeypatch.setattr("common.git.head", lambda _: "abc")

    with caplog.at_level("WARNING", logger="gitops.github"):
        out = github.pr_checkout("/clone", 4)

    assert out["state"] == "" and out["fallback"] is False
    assert "gh pr view 4 in /clone gave no state (exit 0)" in caplog.text


def _git(cwd, *args):
    from common.exec import run as real_run
    return real_run(["git", *args], cwd=str(cwd)).stdout.strip()


def test_a_pull_ref_is_checked_out_with_real_git_and_a_retry_after_it_succeeds_again(tmp_path, monkeypatch):
    # A remote whose PR head lives only at refs/pull/9/head, as on GitHub once the head branch is deleted.
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    for name, value in (("user.email", "t@example.com"), ("user.name", "t")):
        _git(work, "config", name, value)
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "commit", "-q", "--allow-empty", "-m", "pr head")
    pr_head = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-q", "origin", "HEAD:refs/pull/9/head")
    _git(work, "reset", "-q", "--hard", "HEAD~1")

    from common.exec import run as real_run

    def gh_fake_git_real(cmd, cwd=None, check=True, env=None):
        if cmd[0] == "gh" and cmd[1:3] == ["pr", "checkout"]:
            return RunResult("", GONE, 1)
        if cmd[0] == "gh":
            return RunResult(json.dumps({"state": "MERGED"}), "", 0)
        return real_run(cmd, cwd=cwd, check=check, env=env)

    monkeypatch.setattr("common.github.ensure_git_auth", lambda: True)
    monkeypatch.setattr("common.github.run", gh_fake_git_real)

    first = github.pr_checkout(str(work), 9)
    again = github.pr_checkout(str(work), 9)

    assert first == again == {"number": 9, "branch": "pr-9", "head": pr_head, "fallback": True, "state": "MERGED"}


def test_a_pr_that_does_not_exist_is_a_terminal_error(monkeypatch):
    rec = RecordingRun(RunResult("", "GraphQL: Could not resolve to a PullRequest with the number of 99999.", 1))
    _patch(monkeypatch, rec)

    with pytest.raises(github.PRCheckoutError) as e:
        github.pr_checkout("/clone", 99999)
    assert e.value.terminal is True
    assert len(rec.calls) == 1


def test_a_repository_the_account_cannot_see_is_a_terminal_error(monkeypatch):
    _patch(monkeypatch, RecordingRun(RunResult("", "GraphQL: Could not resolve to a Repository with the name 'o/private'.", 1)))
    with pytest.raises(github.PRCheckoutError) as e:
        github.pr_checkout("/clone", 3, pr_repo="o/private")
    assert e.value.terminal is True
    assert "this token cannot see it" in str(e.value)


def test_an_http_404_from_gh_is_terminal_and_names_the_token(monkeypatch):
    _patch(monkeypatch, RecordingRun(RunResult("", "HTTP 404: Not Found (https://api.github.com/graphql)", 1)))
    with pytest.raises(github.PRCheckoutError) as e:
        github.pr_checkout("/clone", 3, pr_repo="o/private")
    assert e.value.terminal is True
    assert "this token cannot see it" in str(e.value)


def test_repository_not_found_from_git_fetch_is_terminal_and_names_the_token(monkeypatch):
    rec = RecordingRun(RunResult("", GONE, 1), RunResult(json.dumps({"state": "MERGED"}), "", 0),
                       RunResult("", "remote: Repository not found.\nfatal: repository 'https://github.com/o/private.git/' not found", 128))
    _patch(monkeypatch, rec)
    with pytest.raises(github.PRCheckoutError) as e:
        github.pr_checkout("/clone", 3, pr_repo="o/private")
    assert e.value.terminal is True
    assert "this token cannot see it" in str(e.value)


def test_a_head_branch_gone_message_is_recognised_whatever_its_case(monkeypatch):
    rec = RecordingRun(RunResult("", GONE.upper(), 1), RunResult(json.dumps({"state": "MERGED"}), "", 0),
                       RunResult("", "", 0), RunResult("", "", 0))
    _patch(monkeypatch, rec)
    monkeypatch.setattr("common.git._current_branch", lambda _: "pr-3")
    monkeypatch.setattr("common.git.head", lambda _: "abc")
    assert github.pr_checkout("/clone", 3)["fallback"] is True


def test_a_credential_error_on_checkout_stays_retryable_so_a_renewed_token_gets_past_it(monkeypatch):
    for stderr in ("To get started with GitHub CLI, please run:  gh auth login",
                   "HTTP 401: Bad credentials (https://api.github.com/graphql)",
                   "git@github.com: Permission denied (publickey).",
                   "GraphQL: Resource not accessible by integration (repository.pullRequest)"):
        _patch(monkeypatch, RecordingRun(RunResult("", stderr, 1)))
        with pytest.raises(github.PRCheckoutError) as e:
            github.pr_checkout("/clone", 3)
        assert e.value.terminal is False, stderr


def test_a_network_or_rate_limit_error_on_checkout_stays_retryable(monkeypatch):
    for stderr in ("error connecting to api.github.com\ncheck your internet connection",
                   "HTTP 403: API rate limit exceeded for user ID 1."):
        rec = RecordingRun(RunResult("", stderr, 1))
        _patch(monkeypatch, rec)
        with pytest.raises(github.PRCheckoutError) as e:
            github.pr_checkout("/clone", 7)
        assert e.value.terminal is False, stderr


def test_the_checkout_task_fails_terminally_only_for_a_terminal_error(fake_task_input, monkeypatch):
    def terminal(*_a, **_k):
        raise github.PRCheckoutError("PR not found", terminal=True)

    def transient(*_a, **_k):
        raise github.PRCheckoutError("rate limit", terminal=False)

    monkeypatch.setattr("common.github.pr_checkout", terminal)
    assert pr_checkout(fake_task_input(repoPath="/c", number=1)).status == TaskResultStatus.FAILED_WITH_TERMINAL_ERROR
    monkeypatch.setattr("common.github.pr_checkout", transient)
    assert pr_checkout(fake_task_input(repoPath="/c", number=1)).status == TaskResultStatus.FAILED


def test_pr_checkout_uses_upstream_selector_but_keeps_local_checkout(fake_task_input, monkeypatch):
    captured = {}

    def checkout(repo_path, number, *, pr_repo=None, branch=None, force=False):
        captured.update(repo_path=repo_path, number=number, pr_repo=pr_repo,
                        branch=branch, force=force)
        return {"number": number, "branch": branch, "head": "abcdef012345"}

    monkeypatch.setattr("common.github.pr_checkout", checkout)
    result = pr_checkout(fake_task_input(
        repoPath="/contributor-fork", repo="upstream/project", number=136,
        branch="fix/fork-pr", force="true",
    ))

    assert captured == {
        "repo_path": "/contributor-fork", "number": 136,
        "pr_repo": "upstream/project", "branch": "fix/fork-pr", "force": True,
    }
    assert result.output_data["branch"] == "fix/fork-pr"


# --- pr_submit_review --------------------------------------------------------

def test_a_review_of_a_merged_pr_is_posted_as_a_comment_and_says_so(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult(json.dumps({"html_url": "u"}), "", 0))
    _patch(monkeypatch, rec)

    result = pr_submit_review(fake_task_input(repo="o/n", number=4, prState="MERGED",
                                              structured={"summary": "LGTM", "verdict": "approve"},
                                              event="APPROVE"))

    assert rec.calls[0]["payload"]["event"] == "COMMENT"
    assert result.output_data["event"] == "COMMENT"
    assert "MERGED" in result.output_data["note"] and "APPROVE" in result.output_data["note"]


def test_changes_requested_on_a_closed_pr_are_posted_as_requested(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult(json.dumps({"html_url": "u"}), "", 0))
    _patch(monkeypatch, rec)

    result = pr_submit_review(fake_task_input(repo="o/n", number=6, prState="closed",
                                              structured={"verdict": "request_changes"}))

    assert rec.calls[0]["payload"]["event"] == "REQUEST_CHANGES"
    assert result.output_data["note"] == ""


def test_a_review_of_an_open_pr_keeps_its_event_and_has_no_note(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult(json.dumps({"html_url": "u"}), "", 0))
    _patch(monkeypatch, rec)

    result = pr_submit_review(fake_task_input(repo="o/n", number=5, prState="OPEN",
                                              structured={"summary": "LGTM", "verdict": "approve"}))

    assert rec.calls[0]["payload"]["event"] == "APPROVE"
    assert result.output_data["note"] == ""


def test_pr_submit_review_request_changes_argv_and_payload(
    fake_task_input, monkeypatch, load_fixture
):
    rec = RecordingRun(RunResult(json.dumps(load_fixture("gh_review_response.json")), "", 0))
    _patch(monkeypatch, rec)

    structured = {
        "verdict": "request_changes",
        "summary": "Please cap the backoff.",
        "comments": [{"path": "workers/common/git.py", "line": 42, "body": "cap it"}],
    }
    task = fake_task_input(repo="conductor-oss/conductor-agents", number=42,
                           structured=structured)
    result = pr_submit_review(task)

    call = rec.calls[0]
    assert call["cmd"][:5] == [
        "gh", "api", "repos/conductor-oss/conductor-agents/pulls/42/reviews",
        "--method", "POST",
    ]
    assert call["payload"] == {
        "body": "Please cap the backoff.",
        "event": "REQUEST_CHANGES",
        "comments": [{"path": "workers/common/git.py", "line": 42,
                      "side": "RIGHT", "body": "cap it"}],
    }
    out = result.output_data
    assert out["event"] == "REQUEST_CHANGES"
    assert out["inlineCount"] == 1
    assert out["inline"] is True
    assert out["url"].endswith("#pullrequestreview-987654321")


def test_pr_submit_review_approves_clean_review(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult('{"html_url": "u"}', "", 0))
    _patch(monkeypatch, rec)

    task = fake_task_input(repo="o/n", number=1,
                           structured={"verdict": "approve", "summary": "LGTM",
                                       "comments": []})
    result = pr_submit_review(task)

    assert rec.calls[0]["payload"] == {
        "body": "LGTM", "event": "APPROVE", "comments": [],
    }
    assert result.output_data["event"] == "APPROVE"


def test_pr_submit_review_accepts_json_string_structured(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult('{"html_url": "u"}', "", 0))
    _patch(monkeypatch, rec)

    structured = json.dumps({"verdict": "approve", "summary": "LGTM", "comments": []})
    task = fake_task_input(repo="o/n", number=2, structured=structured)
    result = pr_submit_review(task)

    assert rec.calls[0]["payload"]["event"] == "APPROVE"
    assert result.output_data["inlineCount"] == 0


def test_pr_submit_review_human_event_overrides_agent_verdict(fake_task_input, monkeypatch):
    rec = RecordingRun(RunResult('{"html_url": "u"}', "", 0))
    _patch(monkeypatch, rec)

    task = fake_task_input(
        repo="o/n", number=2, event="REQUEST_CHANGES",
        structured={"verdict": "approve", "summary": "Please add the missing test.",
                    "comments": []},
    )
    result = pr_submit_review(task)

    assert rec.calls[0]["payload"]["event"] == "REQUEST_CHANGES"
    assert rec.calls[0]["payload"]["body"] == "Please add the missing test."
    assert result.output_data["event"] == "REQUEST_CHANGES"


def test_pr_submit_review_falls_back_to_summary_only(fake_task_input, monkeypatch):
    """If GitHub rejects inline anchoring (422), the review must still land as a
    summary-only comment with the findings folded into the body."""
    rec = RecordingRun(
        RunError("gh api reviews", 1, "", "422: line not part of the diff"),  # inline attempt
        RunResult('{"html_url": "u2"}', "", 0),                               # summary-only retry
    )
    _patch(monkeypatch, rec)

    structured = {
        "verdict": "request_changes",
        "summary": "Findings:",
        "comments": [{"path": "a.py", "line": 9999, "body": "unanchorable"}],
    }
    result = pr_submit_review(fake_task_input(repo="o/n", number=3, structured=structured))

    out = result.output_data
    assert out["inline"] is False
    assert out["inlineCount"] == 0
    # First attempt carried inline comments; retry dropped them and folded in the text.
    assert rec.calls[0]["payload"]["comments"]
    assert "comments" not in rec.calls[1]["payload"]
    assert "a.py:9999" in rec.calls[1]["payload"]["body"]


def test_paginated_issue_comments_keep_multiline_bodies_and_unicode_separators(monkeypatch):
    comments = [{"id": 7, "body": "First line\nSecond line"}, {"id": 8, "body": "Before\u2028after"}]
    stream = "\n".join(json.dumps(comment, ensure_ascii=False) for comment in comments) + "\n"
    rec = RecordingRun(RunResult(stream, "", 0))
    _patch(monkeypatch, rec)

    assert github.issue_comments("o/r", 9) == comments


def test_pr_comments_appends_authenticated_actions_failure_context(monkeypatch):
    """A CI link in actionable feedback contributes the failed compiler log tail."""
    meta = {
        "number": 9, "title": "Fix MCP", "headRefName": "fix", "baseRefName": "main",
        "url": "https://github.com/o/r/pull/9", "headRepositoryOwner": {"login": "o"},
        "headRepository": {"name": "r"},
    }
    action_meta = {"workflowName": "build", "conclusion": "failure",
                   "jobs": [{"databaseId": 77, "name": "compile", "conclusion": "failure"}]}
    rec = RecordingRun(
        RunResult(json.dumps(meta), "", 0),
        RunResult(json.dumps({"user": {"login": "reviewer"},
                               "body": "Please fix CI https://github.com/o/r/actions/runs/123"}), "", 0),
        RunResult("", "", 0), RunResult("", "", 0),
        RunResult(json.dumps(action_meta), "", 0),
        RunResult("compile output\nerror: duplicate @ConfigurationProperties for mcp.process.pool in McpBootAutoConfiguration.java\n", "", 0),
    )
    _patch(monkeypatch, rec)

    out = github.pr_comments("o/r", 9)

    assert "## Conversation comments" in out["feedback"]
    assert "## Linked context (untrusted external material)" in out["feedback"]
    assert "duplicate @ConfigurationProperties" in out["feedback"]
    assert out["linkCount"] == 1
    assert out["linkedReferences"][0]["kind"] == "github-actions"
    assert rec.calls[1]["cmd"][-3:] == ["--paginate", "--jq", ".[] | @json"]
    assert rec.calls[4]["cmd"][:6] == ["gh", "run", "view", "123", "--repo", "o/r"]
    assert rec.calls[5]["cmd"][-3:] == ["--job", "77", "--log-failed"]


def test_pr_comments_scopes_actions_job_url_to_requested_job(monkeypatch):
    meta = {
        "number": 9, "title": "Fix MCP", "headRefName": "fix", "baseRefName": "main",
        "url": "https://github.com/o/r/pull/9", "headRepositoryOwner": {"login": "o"},
        "headRepository": {"name": "r"},
    }
    action_meta = {
        "workflowName": "CI", "conclusion": "failure",
        "jobs": [
            {"databaseId": 92806090468, "name": "build", "conclusion": "failure"},
            {"databaseId": 92806653120, "name": "Unit Test results", "conclusion": "failure"},
        ],
    }
    job_url = "https://github.com/o/r/actions/runs/31159405218/job/92806090468"
    rec = RecordingRun(
        RunResult(json.dumps(meta), "", 0),
        RunResult(json.dumps({"user": {"login": "reviewer"},
                               "body": f"Fix {job_url}"}), "", 0),
        RunResult("", "", 0), RunResult("", "", 0),
        RunResult(json.dumps(action_meta), "", 0),
        RunResult("spotlessJavaCheck FAILED\n", "", 0),
    )
    _patch(monkeypatch, rec)

    out = github.pr_comments("o/r", 9)

    assert out["linkCount"] == 1
    assert "Matched job: build" in out["feedback"]
    log_calls = [call["cmd"] for call in rec.calls if "--log-failed" in call["cmd"]]
    assert log_calls == [[
        "gh", "run", "view", "31159405218", "--repo", "o/r",
        "--job", "92806090468", "--log-failed",
    ]]


def test_ci_excerpts_keep_a_failed_test_and_its_cause_before_a_long_successful_tail():
    warning = "WARN jdbc -- Error: SELECT denied for system table\n"
    failed = ("ArchiveTest > parallelReads() FAILED\n"
              "    ExecutionException at ArchiveTest.java:118\n"
              "    Caused by: NoSuchMethodError at ArchiveTest.java:179\n")
    evidence = linked_context._ci_excerpt(warning * 200 + failed + "migrated schema\n" * 300, 1000)
    assert len(evidence) <= 1000
    assert evidence.startswith(failed.rstrip())


def test_run_link_keeps_available_logs_when_generated_check_has_no_archive():
    class API:
        @staticmethod
        def run_view(_repo, _run_id):
            return {
                "workflowName": "CI", "conclusion": "failure",
                "jobs": [
                    {"databaseId": 10, "name": "build", "conclusion": "failure"},
                    {"databaseId": 11, "name": "Unit Test results", "conclusion": "failure"},
                ],
            }

        @staticmethod
        def run_failed_logs(_repo, _run_id, *, job_id=None):
            if job_id == "11":
                raise RunError("gh run view", 1, "", "log not found: 11")
            return "build error"

    refs, warnings, _used = linked_context.resolve(
        ["https://github.com/o/r/actions/runs/123"], API,
    )

    assert warnings == []
    assert len(refs) == 1
    assert "build error" in refs[0]["content"]
    assert "Unit Test results: gh run view exited 1" in refs[0]["content"]


def test_pr_diff_uses_paginated_rest_files(monkeypatch):
    rec = RecordingRun(
        RunResult('{"base": {"ref": "main"}}', "", 0),
        RunResult('{"filename": "a.py"}\n{"filename": "b.py"}\n', "", 0),
        RunResult("diff --git a/a.py b/a.py\n", "", 0),
    )
    _patch(monkeypatch, rec)

    out = github.pr_diff("o/r", 12)

    assert out["changedFiles"] == ["a.py", "b.py"]
    assert rec.calls[1]["cmd"] == [
        "gh", "api", "repos/o/r/pulls/12/files?per_page=100", "--paginate", "--jq", ".[] | @json",
    ]


def test_link_extraction_redacts_credentials_and_caps_deduplicates():
    urls, warnings = linked_context.extract_urls([
        "https://example.com/a?utm_source=x https://example.com/a",
        "https://example.com/s?token=secret http://example.com/no",
    ])
    assert urls == ["https://example.com/a"]
    assert any("credential-bearing" in warning and "secret" not in warning for warning in warnings)
    assert any("non-HTTPS" in warning for warning in warnings)


def test_review_collects_uploads_from_the_pr_body_and_all_three_discussion_surfaces(monkeypatch):
    prefix = "https://github.com/user-attachments/files"
    urls = [f"{prefix}/{i}/notes.md" for i in range(1, 6)]
    meta = {"number": 9, "body": f"[Original report]({urls[0]})"}
    def comment(url):
        return json.dumps({"user": {"login": "reviewer"}, "body": url})
    rec = RecordingRun(RunResult(json.dumps(meta), "", 0),
                       RunResult(comment(urls[1]) + "\n" + comment(github.HARNESS_MARKER + urls[4]), "", 0),
                       RunResult(comment(urls[2]), "", 0), RunResult(comment(urls[3]), "", 0))
    _patch(monkeypatch, rec)
    out = github.pr_comments("org/project", 9)
    assert "body" in rec.calls[0]["cmd"][-1].split(",")
    assert out["attachments"] == {"repo": "org/project", "urls": urls[:4]}
    assert out["commentCount"] == 3 and out["linkCount"] == 0


def test_large_pr_discussion_stays_on_the_checkout_for_initial_review_and_investigation(tmp_path):
    import json
    from pathlib import Path
    from gitops.tasks import _review_feedback

    definition = json.loads((Path(__file__).resolve().parents[1] / "workflows/pr_review.json").read_text())
    refs = [t["taskReferenceName"] for t in definition["tasks"]]
    assert refs.index("clone") < refs.index("fb") < refs.index("review")
    assert definition["tasks"][refs.index("fb")]["inputParameters"]["repoPath"] == "${clone.output.repoPath}"
    def reviewers(node):
        if isinstance(node, dict):
            if node.get("name") == "coding_agent":
                yield node
            for child in node.values():
                yield from reviewers(child)
        elif isinstance(node, list):
            for child in node:
                yield from reviewers(child)

    assert {step["taskReferenceName"]: step["inputParameters"]["promptContext"]["feedback"]
            for step in reviewers(definition["tasks"])} == {
                "review": "${fb.output.feedback}", "review_investigation": "${fb.output.feedback}"}
    assert _review_feedback("A small discussion", "") == "A small discussion"
    (tmp_path / ".git").mkdir()
    original = "Earlier reviews\n" + ("é" * 20000) + "\nLatest comment"
    excerpt = _review_feedback(original, str(tmp_path))
    assert len(excerpt.encode()) < 16000
    assert ".git/factory-review-discussion.md" in excerpt and "Latest comment" in excerpt
    assert (tmp_path / ".git/factory-review-discussion.md").read_text() == original
