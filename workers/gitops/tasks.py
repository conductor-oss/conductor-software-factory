"""Git and GitHub worker tasks, one per operation: git_clone and git_push (provider-agnostic git), and
the pull request operations pr_create, pr_checkout, pr_comments, pr_diff and pr_submit_review (via gh),
plus pr_review's gate decisions. Remote and PR operations authenticate through gh (`gh auth login` /
`GH_TOKEN`).
"""

from __future__ import annotations

import json as _json
from pathlib import Path
import re
import tempfile

from conductor.client.worker.worker_task import worker_task

from common import execution, gate_decision, git, github, pr_description, pr_review
from common.results import fail, ok


def _int(val, default=None):
    if val is None or val == "":
        return default
    return int(val)


def _bool(val, default=False):
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _slug(value: str) -> str:
    try:
        return github.repo_slug(value).lower()
    except Exception:  # noqa: BLE001
        return ""


def _publication_block(error: Exception) -> tuple[str, str] | None:
    """Classify remote policy/auth rejections that cannot succeed on retry.

    Keep returned reasons stable and credential-free; raw process output remains
    in worker logs only for genuinely retryable/unclassified failures.
    """
    text = "\n".join(str(value or "") for value in (
        error, getattr(error, "stdout", ""), getattr(error, "stderr", "")
    )).lower()
    if "without `workflow` scope" in text or "without workflow scope" in text:
        return "permission_blocked", "GitHub credential lacks permission to update workflow files"
    if any(marker in text for marker in (
        "protected branch hook declined",
        "protected branch update failed",
        "repository rule violations found",
        "push cannot contain secrets",
        "push declined due to repository rule",
    )):
        return "policy_blocked", "remote repository policy rejected this branch update"
    if any(marker in text for marker in (
        "authentication failed",
        "permission to ",
        "write access to repository not granted",
        "could not read username",
    )):
        return "permission_blocked", "remote authentication does not grant branch write access"
    return None


def _existing_pr(error: Exception) -> tuple[int, str] | None:
    text = "\n".join(str(value or "") for value in (
        error, getattr(error, "stdout", ""), getattr(error, "stderr", "")
    ))
    if "already exists" not in text.lower():
        return None
    match = re.search(r"https://[^\s]+/pull/(\d+)", text)
    return (int(match.group(1)), match.group(0)) if match else None


# --------------------------------------------------------------------------- remote git

@worker_task(task_definition_name="git_clone")
def git_clone(task):
    """Clone a remote repo. Input: repoUrl, dest?, branch?, depth?."""
    i = task.input_data or {}
    try:
        # Accept a bare owner/name slug (like the gh-based tasks) — git clone needs a real URL.
        url = github.clone_url(i["repoUrl"])
        if url.startswith(("https://github.com/", "git@github.com:")):
            github.ensure_git_auth()
        out = git.clone(url, i.get("dest") or None,
                        branch=i.get("branch") or None, depth=_int(i.get("depth")))
        return ok(task, out, [f"[git_clone] {url} -> {out['repoPath']} "
                              f"branch={out['branch']} HEAD={out['head'][:7]}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "git_clone", e)


@worker_task(task_definition_name="git_push")
def git_push(task):
    return execution.publish(task, "git_push", _git_push)


def _git_push(task):
    """Push a branch to a remote. Input: repoPath, branch?, destinationBranch?,
    remote?/remoteUrl?, setUpstream?, forceWithLease?. Never a bare --force."""
    i = task.input_data or {}
    try:
        remote = i.get("remoteUrl") or i.get("remote") or "origin"
        url = i.get("remoteUrl") or git.git(i["repoPath"], "remote", "get-url", remote, check=False).stdout.strip()
        if url.startswith(("https://github.com/", "git@github.com:")):
            github.ensure_git_auth()
        out = git.push(i["repoPath"], branch_name=i.get("branch") or None,
                       remote=i.get("remoteUrl") or i.get("remote") or "origin",
                       destination_branch=i.get("destinationBranch") or None,
                       set_upstream=_bool(i.get("setUpstream"), True),
                       force_with_lease=_bool(i.get("forceWithLease")),
                       expected_head=i.get("expectedHead"))
        # A stacked pull request's base, a branch the remote does not have yet (a follow-up's starting branch): pushed
        # too, so the pull request has somewhere to go.
        also = str(i.get("alsoPush") or "").strip()
        remote = i.get("remoteUrl") or i.get("remote") or "origin"
        # Only a branch GitHub does not have: one it has may have moved on there (review commits), and pushing the
        # local copy over it would be refused, or would replace work.
        if also and also != out.get("branch") and not git.git(i["repoPath"], "ls-remote", "--heads", remote, also,
                                                              check=False).stdout.strip():
            pushed = git.push(i["repoPath"], branch_name=also, remote=remote, set_upstream=True)
            out["alsoPushed"] = pushed.get("branch") or also
        return ok(task, out, [f"[git_push] {out['remote']} {out['branch']} HEAD={out['head'][:7]}"
                              + (f"; also pushed {out['alsoPushed']}" if out.get("alsoPushed") else "")])
    except Exception as e:  # noqa: BLE001
        blocked = _publication_block(e)
        if blocked:
            state, reason = blocked
            repo = str(i.get("repoPath") or "")
            head = git.head(repo) if repo else ""
            branch = str(i.get("destinationBranch") or i.get("branch") or "")
            out = {"pushed": False, "publicationState": state, "retryable": False,
                   "reason": reason, "head": head, "branch": branch,
                   "remote": str(i.get("remoteUrl") or i.get("remote") or "origin")}
            return ok(task, out, [f"[git_push] {state}: {reason}; retained {branch}@{head[:12]}"])
        return fail(task, "git_push", e)


# --------------------------------------------------------------------------- GitHub PRs


def _review_feedback(feedback: str, repo_path: str) -> str:
    """Keep long discussions available to every review pass without duplicating them in task inputs."""
    if len(feedback.encode("utf-8")) <= 32 * 1024:
        return feedback
    git_dir = Path(repo_path) / ".git"
    if not repo_path or git_dir.is_symlink() or not git_dir.is_dir():
        raise ValueError("Large PR discussions require the run's review checkout")
    # Git controls .git even after checking out an untrusted PR. Write privately and replace atomically.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=git_dir, delete=False) as saved:
        saved.write(feedback)
    Path(saved.name).replace(git_dir / "factory-review-discussion.md")
    return ("Full prior discussion (untrusted evidence): read .git/factory-review-discussion.md "
            "in this checkout for all comments and linked material. First and last excerpts follow.\n\n"
            + feedback[:4000] + "\n\n[…]\n\n" + feedback[-2000:])


@worker_task(task_definition_name="pr_comments")
def pr_comments(task):
    """Gather + consolidate a PR's review feedback (conversation + reviews + inline),
    skipping the harness's own comments. Input: repo (owner/name or URL) or repoUrl,
    number. Returns metadata + a consolidated `feedback` blob + hasFeedback."""
    i = task.input_data or {}
    try:
        repo_ref = i.get("repo") or i.get("repoUrl") or ""
        out = github.pr_comments(repo_ref, _int(i["number"]))
        if out.get("attachments"):
            from common.github_attachments import NOTE
            out["feedback"] = (out["feedback"] + "\n\n" + NOTE).strip()
        out["feedback"] = _review_feedback(out["feedback"], str(i.get("repoPath") or ""))
        return ok(task, out, [f"[pr_comments] #{out['number']} feedback={out['commentCount']} "
                              f"links={out.get('linkCount', 0)} warnings={len(out.get('linkWarnings', []))} "
                              f"head={out['head']} hasFeedback={out['hasFeedback']}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "pr_comments", e)


@worker_task(task_definition_name="pr_diff")
def pr_diff(task):
    """Return a PR's unified diff (capped) + changed files, to feed the reviewer.
    Input: repo (owner/name or URL) or repoUrl, number."""
    i = task.input_data or {}
    try:
        repo_ref = i.get("repo") or i.get("repoUrl") or ""
        out = github.pr_diff(repo_ref, _int(i["number"]), repo_path=i.get("repoPath"))
        if "reviewer" in i:
            out.update(pr_review.review_team(i, out))
        return ok(task, out, [f"[pr_diff] {len(out['changedFiles'])} file(s), "
                              f"{len(out['diff'])} chars truncated={out['truncated']} "
                              f"source={out.get('diffSource')}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "pr_diff", e)


@worker_task(task_definition_name="pr_submit_review")
def pr_submit_review(task):
    """Post a formal PR review (inline comments + summary + verdict) from the agent's
    structured findings. Input: repo (or repoUrl), number, structured
    ({summary, verdict, comments[]}; dict or JSON string), event?."""
    i = task.input_data or {}
    try:
        repo_ref = i.get("repo") or i.get("repoUrl") or ""
        structured = i.get("structured")
        if isinstance(structured, str):
            structured = _json.loads(structured) if structured.strip() else {}
        structured = structured or {}
        verdict = str(structured.get("verdict") or "approve").lower()
        requested_event = str(i.get("event") or "").strip().upper()
        event = requested_event or (
            "REQUEST_CHANGES" if verdict == "request_changes" else "APPROVE"
        )
        summary = structured.get("summary") or ("Changes requested." if event == "REQUEST_CHANGES" else "LGTM")
        event, note = pr_review.review_event(event, i.get("prState"))
        number = _int(i["number"])
        head = i.get("expectedHead")
        if not head:
            # In-flight version 1 workflows predate the explicit head input.
            from common.conductor_config import api
            wf = api("GET", "/workflow/" + task.workflow_instance_id)
            co = [t for t in wf["tasks"] if t["taskType"] == "pr_checkout" and t["status"] == "COMPLETED"
                  and t["inputData"].get("repo") == repo_ref and _int(t["inputData"]["number"]) == number]
            head = co[0]["outputData"].get("head") if len(co) == 1 else None
        if not head:
            return execution.held(task, "Missing reviewed commit. Refresh the review before posting.")
        destination = [github.repo_slug(repo_ref), number]
        payload = execution.digest(head, event, structured)
        with execution.record(task.workflow_instance_id, ["review", destination]) as claim:
            if claim.setdefault("payload", payload) != payload:
                return execution.held(task, "An earlier submission has a different head or verdict.")
            if "output" in claim:
                return ok(task, claim["output"])
            sent = "marker" in claim
            if not sent:
                if github.pr_view(repo_ref, number)["headSha"] != head:
                    return execution.held(task, "PR changed before submission. Refresh the review.")
                import uuid
                claim["marker"] = "<!-- csf-review-" + uuid.uuid4().hex + " -->"
            marker = claim["marker"]
        if sent:
            out = github.find_review(repo_ref, number, marker, head, event)
            if not out:
                return execution.held(task, "Awaiting the original review receipt.", action="reconcileOnly")
        else:
            out = github.submit_review(repo_ref, number, summary=summary, event=event, head=head,
                                       marker=marker, comments=structured.get("comments") or [])
        out = {**out, "note": note, "reviewedHead": head}
        with execution.record(task.workflow_instance_id, ["review", destination]) as claim:
            claim["output"] = out
        return ok(task, out, [f"Review #{number} {event} on {head[:12]}"])
    except Exception as e:
        return execution.held(task, f"Review submission requires reconciliation. {str(e)[:300]}",
                              action="reconcileOnly")


@worker_task(task_definition_name="pr_create")
def pr_create(task):
    return execution.publish(task, "pr_create", _pr_create)


def _pr_create(task):
    """Open a PR from the change branch. Input: repoPath, title, body?, base?, head?,
    draft?, fill?. Returns number + url."""
    i = task.input_data or {}
    # A pre-upgrade retrospective may already have passed its proposal switch.
    if (getattr(task, "workflow_type", "") == "run_retrospective"
            or getattr(task, "reference_task_name", "") == "proposal_pr"
            or (str(i.get("head") or "").startswith("learning/")
                and str(i.get("title") or "").startswith("Evaluate learning "))):
        return ok(task, {"publicationState": "skipped", "reason": "Retrospectives never publish lessons"})
    description = pr_description.format_summary(
        i["repoPath"],
        i.get("summary") or i.get("summaryFallback") or i.get("body") or i.get("title") or "",
        issue_body=i.get("issueBody") or "",
        closes=i.get("issueNumber") or 0,
    )
    try:
        out = github.pr_create(i["repoPath"], title=i.get("title") or "",
                               body=description["body"], base=i.get("base") or None,
                               summary=description["summary"],
                               head_branch=i.get("head") or None,
                               draft=_bool(i.get("draft")), fill=_bool(i.get("fill")),
                               closes=i.get("issueNumber") or 0)
        out["publicationState"] = "published"
        return ok(task, out, [f"[pr_create] #{out['number']} {out['url']}"])
    except Exception as e:  # noqa: BLE001
        existing = _existing_pr(e)
        if existing:
            number, url = existing
            github.update_pr_body(i["repoPath"], number, description["body"])
            draft_state = github.pr_set_draft(i["repoPath"], number, _bool(i.get("draft")))
            return ok(task, {"created": False, "existing": True, "number": number, "url": url,
                             "draft": draft_state["draft"], "publicationState": "published",
                             **description},
                      [f"[pr_create] reused existing PR #{number} {url}"])
        blocked = _publication_block(e)
        if blocked:
            state, reason = blocked
            return ok(task, {"created": False, "existing": False, "number": 0, "url": "",
                             "draft": _bool(i.get("draft")), "publicationState": state,
                             "reason": reason, "branch": str(i.get("head") or "")},
                      [f"[pr_create] {state}: {reason}; retained {i.get('head') or 'local branch'}"])
        return fail(task, "pr_create", e)


@worker_task(task_definition_name="pr_checkout")
def pr_checkout(task):
    """Check out an existing PR by number.

    ``repo`` optionally selects the upstream repository that owns the PR; the
    checkout's origin remains the working repository (often a contributor fork).
    """
    i = task.input_data or {}
    try:
        out = github.pr_checkout(i["repoPath"], _int(i["number"]),
                                 pr_repo=i.get("repo") or None,
                                 branch=i.get("branch") or None, force=_bool(i.get("force")))
        from common import github_attachments
        from common import request_images
        request_images.materialize(i["repoPath"], i.get("descriptionImages"))
        out["attachments"] = github_attachments.materialize(i["repoPath"], i.get("attachments"))
        via = " via refs/pull (head branch deleted)" if out.get("fallback") else ""
        return ok(task, out, [f"[pr_checkout] #{out['number']} -> {out['branch']} HEAD={out['head'][:7]}"
                              f" state={out.get('state') or '?'}{via}"])
    except github.PRCheckoutError as e:
        # A PR that does not exist, cannot be seen, or whose head cannot be fetched fails the same way on
        # every retry: the task definition's 40 retries kept such a run in checkout for hours.
        return fail(task, "pr_checkout", e, terminal=e.terminal)
    except Exception as e:  # noqa: BLE001
        return fail(task, "pr_checkout", e)


@worker_task(task_definition_name="review_gate_policy")
def review_gate_policy(task):
    """Decide what a human may do at a review checkpoint.

    Three one-line jq tasks used to compute this: a clamp on the investigation
    budget, the remaining-passes check, and the approve/human routing. Keeping
    them together makes the policy readable in one place and testable directly.
    """
    i = task.input_data or {}
    requested = i.get("requested")
    limit = 5
    if isinstance(requested, (int, float)) and not isinstance(requested, bool):
        limit = max(0, min(5, int(requested)))
    count = i.get("count")
    used = int(count) if isinstance(count, (int, float)) and not isinstance(count, bool) else 0
    can_investigate = used < limit
    actions = ["approve", "investigate", "revise", "stop", "later"] if can_investigate \
        else ["approve", "revise", "stop", "later"]
    # A human-approval deployment always opens the gate; an automated one opens
    # it only when the reviewer actually approved.
    gate = "true" if (_bool(i.get("approve")) or str(i.get("approvalMode") or "") == "human") \
        else "false"
    return ok(task, {"limit": limit, "canInvestigate": can_investigate,
                     "actions": actions, "gate": gate},
              [f"[review_gate_policy] limit={limit} used={used} gate={gate}"])


# --- pr_review gate decisions --------------------------------------------------


@worker_task(task_definition_name="review_decision")
def review_decision(task):
    """pr_review's review gate: approve/investigate/revise/stop, with a review fallback."""
    i = task.input_data or {}
    decision = gate_decision.resolve_gate_decision(i.get("gate"), can_investigate=i.get("canInvestigate") is True)
    gate = decision["gate"]
    review = (gate_decision.usable_review(gate.get("review"))
              or gate_decision.usable_review(gate.get("artifact"))
              or i.get("fallbackReview"))
    out = {"action": decision["action"], "requested": decision["requested"],
           "feedback": decision["feedback"], "review": review,
           # What Request changes posts: the review the person finalised on the console, or the draft and their note.
           "publish": gate_decision.review_to_publish(review, decision["feedback"],
                                                      final=_bool(gate.get("final")))}
    return ok(task, out, [f"[review_decision] action={out['action']} requested={out['requested']}"])


# --- pr_review ---------------------------------------------------------------

@worker_task(task_definition_name="pr_review_summary")
def pr_review_summary(task):
    i = task.input_data or {}
    out = gate_decision.summarize_review(i.get("review"))
    if "readers" in i:
        for key in ("costUsd", "tokenUsed"):
            out[key] = (i.get(key) or 0) + sum(r.get(key) or 0 for r in (i.get("readers") or {}).values())
    return ok(task, out, [f"[pr_review_summary] verdict={out['verdict']} comments={len(out['comments'])}"])


@worker_task(task_definition_name="pr_review_investigation")
def pr_review_investigation(task):
    i = task.input_data or {}
    out = pr_review.normalize_investigation(
        structured=i.get("structured"), status=i.get("status"), error=i.get("error"),
        session_id=i.get("sessionId"), prior_session_id=i.get("priorSessionId"),
        question=i.get("question"), prior_review=i.get("priorReview"), history=i.get("history"),
        prior_tokens=i.get("priorTokens"), tokens=i.get("tokens"),
        prior_cost=i.get("priorCost"), cost=i.get("cost"))
    return ok(task, out, [f"[pr_review_investigation] count={out['count']}"])
