from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"


def _walk(value):
    if isinstance(value, dict):
        if "taskReferenceName" in value:
            yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _task(workflow: dict, reference: str) -> dict:
    return next(task for task in _walk(workflow) if task["taskReferenceName"] == reference)


def _load(name: str) -> dict:
    return json.loads((WORKFLOWS / f"{name}.json").read_text(encoding="utf-8"))


def test_pr_review_clones_upstream_and_resolves_the_pr_against_it():
    workflow = _load("pr_review")
    assert _task(workflow, "clone")["inputParameters"]["repoUrl"] == "${workflow.input.repo}"
    checkout = _task(workflow, "co")["inputParameters"]
    assert checkout["repo"] == "${workflow.input.repo}"


def test_pr_review_has_bounded_private_investigation_and_direct_publication_decisions():
    workflow = _load("pr_review")
    assert workflow["version"] == 1
    assert workflow["inputTemplate"]["reviewGuidance"] == ""
    assert workflow["inputTemplate"]["maxInvestigationPasses"] == 5
    assert "approvalMode" in workflow["inputParameters"]
    # The gate policy is a worker now: three one-line jq tasks used to clamp the
    # investigation budget, check the remaining passes, and route approve/human.
    gate = _task(workflow, "select_review_gate")
    assert gate["name"] == "review_gate_policy"
    assert gate["inputParameters"]["approvalMode"] == "${workflow.input.approvalMode}"
    # One policy call gives the gate and the investigation limit (a second call only clamped the same number).
    assert gate["inputParameters"]["requested"] == "${workflow.input.maxInvestigationPasses}"
    # The clamp is a worker now, so it is asserted against behaviour rather
    # than against the shape of a jq expression.
    from gitops.tasks import review_gate_policy
    from conductor.client.http.models.task import Task

    def limit(requested):
        task = Task(); task.task_id = "t"; task.workflow_instance_id = "w"
        task.input_data = {"requested": requested}
        return review_gate_policy(task).output_data["limit"]

    assert limit(9) == 5 and limit(-1) == 0 and limit(3) == 3
    # A non-numeric budget must not become an unbounded loop.
    assert limit("many") == 5 and limit(None) == 5 and limit(True) == 5
    loop = _task(workflow, "review_investigation_loop")
    assert loop["type"] == "DO_WHILE"
    assert loop["evaluatorType"] == "graaljs"
    assert "$.review_investigation_loop['iteration'] <= $.maxInvestigationPasses" in \
        loop["loopCondition"]
    assert loop["inputParameters"]["review_investigation_loop"] == \
        "${review_investigation_loop.output}"
    assert loop["inputParameters"]["maxInvestigationPasses"] == \
        "${select_review_gate.output.limit}"
    availability = _task(workflow, "investigation_availability")
    # The available-action set is a worker decision now.
    from gitops.tasks import review_gate_policy
    from conductor.client.http.models.task import Task

    def _actions(count, limit):
        task = Task(); task.task_id = "t"; task.workflow_instance_id = "w"
        task.input_data = {"count": count, "requested": limit}
        return review_gate_policy(task).output_data

    assert "investigate" in _actions(0, 5)["actions"]
    # Once the budget is spent the option disappears rather than looping on.
    assert "investigate" not in _actions(5, 5)["actions"]
    assert _actions(5, 5)["canInvestigate"] is False
    gate = _task(workflow, "review_gate")["inputParameters"]
    assert gate["availableActions"] == "${investigation_availability.output.actions}"
    assert gate["draft"]["investigationHistory"] == "${workflow.variables.investigationHistory}"
    investigation = _task(workflow, "review_investigation")
    assert investigation["optional"] is True
    assert investigation["inputParameters"]["failSoft"] is True
    assert investigation["inputParameters"]["tools"] == ["Read", "Grep", "Glob"]
    assert investigation["inputParameters"]["resumeSessionId"] == \
        "${workflow.variables.reviewSessionId}"
    assert investigation["inputParameters"]["schema"]["required"] == ["answer", "review"]
    normalize = _task(workflow, "normalize_investigation")
    assert normalize["name"] == "pr_review_investigation"
    assert normalize["inputParameters"]["priorSessionId"] == "${workflow.variables.reviewSessionId}"
    refs = {task["taskReferenceName"] for task in _walk(workflow)}
    assert "revise_review" not in refs
    request = _task(workflow, "request_review_changes")["inputParameters"]
    assert request["event"] == "REQUEST_CHANGES"
    # A human "revise" decision must not silently discard the AI's own
    # findings -- confirmed live (PR #1480, review 4903273554): the prior
    # behavior posted only the reviewer's raw feedback text as the entire
    # public GitHub review body, with comments hardcoded to []. The summary
    # now carries the AI's review alongside the reviewer's note, and the
    # AI's own inline comments are preserved rather than dropped. The review
    # decision composes it (gate_decision.review_to_publish); a review the
    # person edited on the console is posted as it stands.
    assert request["currentReview"] == "${normalize_review_decision.output.publish}"
    from common import gate_decision as gd
    draft = {"summary": "Changes requested.", "comments": [
        {"severity": "blocking", "path": "a.py", "line": 3, "body": "fix the retry"}]}
    noted = gd.review_to_publish(draft, "please also add a test", final=False)
    assert noted["summary"] == ("Changes requested.\n\n---\nReviewer note (changes requested):\n"
                                "please also add a test")
    assert noted["comments"] == draft["comments"] and noted["verdict"] == "request_changes"
    edited = gd.review_to_publish({**draft, "summary": "My own words."}, "My own words.", final=True)
    assert edited["summary"] == "My own words."
    assert _task(workflow, "submit")["inputParameters"]["structured"] == \
        "${workflow.variables.currentReview}"
    assert _task(workflow, "submit")["inputParameters"]["event"] == \
        "${workflow.variables.event}"
    review_task = _task(workflow, "normalize_review")
    assert review_task["name"] == "pr_review_summary"
    from common import gate_decision
    assert gate_decision.summarize_review({"comments": []})["summary"] == "LGTM"
    assert workflow["outputParameters"]["investigationHistory"] == \
        "${workflow.variables.investigationHistory}"
    rendered = json.dumps(workflow)
    assert rendered.index('"taskReferenceName": "review_investigation"') < \
        rendered.index('"taskReferenceName": "review_publication_gate"')
    assert rendered.index('"taskReferenceName": "review_publication_gate"') < \
        rendered.index('"taskReferenceName": "submit"')


def test_pr_review_investigation_normalizer_executes_success_and_preserves_session_on_failure():
    from common import pr_review as pr_review_logic

    base = dict(question="Trace callers",
               prior_review={"summary": "LGTM", "verdict": "approve", "comments": []},
               history=[], prior_tokens=10, prior_cost=1.0, prior_session_id="session-1")

    succeeded = pr_review_logic.normalize_investigation(
        **base,
        structured={"answer": "Both callers are safe.",
                   "review": {"summary": "ignored", "verdict": "request_changes", "comments": []}},
        status="success", error="", session_id="session-2", tokens=4, cost=0.5)
    assert {k: succeeded["review"][k] for k in ("summary", "verdict", "comments")} == \
        {"summary": "LGTM", "verdict": "approve", "comments": []}
    assert succeeded["sessionId"] == "session-2"
    assert succeeded["history"][0]["answer"] == "Both callers are safe."
    assert succeeded["count"] == 1 and succeeded["tokenUsed"] == 14 and succeeded["costUsd"] == 1.5

    failed = pr_review_logic.normalize_investigation(
        **base, structured={}, status="failed", error="backend unavailable",
        session_id="", tokens=None, cost=None)
    assert failed["review"] == base["prior_review"]
    assert failed["sessionId"] == "session-1"
    assert failed["history"][0]["status"] == "failed"


def test_review_decision_ignores_an_all_null_draft_and_falls_back_to_the_stored_review(fake_task_input):
    """A gate draft of nulls must not shadow the workflow's stored review.

    This is the second half of the ``normalize_review.output.result`` defect:
    the unresolvable reference made the WAIT draft ``{summary: null, verdict:
    null, comments: null}``, the review form echoed that dict straight back as the
    gate's ``review``, and a truthy-dict ``or`` chain then published an
    approval with every blocking comment dropped.
    """
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from gitops.tasks import review_decision

    stored = {"summary": "Changes requested.", "verdict": "request_changes",
              "comments": [{"severity": "blocking", "path": "a.py", "line": 1, "body": "fix"}]}

    empty_draft = review_decision(fake_task_input(
        gate={"approved": True, "action": "approve",
              "review": {"summary": None, "verdict": None, "comments": None}},
        fallbackReview=stored))
    assert empty_draft.output_data["review"] == stored

    real_draft = review_decision(fake_task_input(
        gate={"approved": True, "action": "approve", "review": stored},
        fallbackReview={"summary": "stale", "verdict": "approve", "comments": []}))
    assert real_draft.output_data["review"] == stored

    # A genuine LGTM carries no comments and must still win over the fallback.
    lgtm = {"summary": "LGTM", "verdict": "approve", "comments": []}
    clean = review_decision(fake_task_input(
        gate={"approved": True, "action": "approve", "review": lgtm}, fallbackReview=stored))
    assert clean.output_data["review"] == lgtm


def test_approval_gates_reopen_after_an_unrecognized_decision_instead_of_blocking():
    # Confirmed live (pr_draft_approval ca41a263): a client completed its gate with
    # {"action": "continue"}, the decision reduced it to "unknown", the SWITCH default
    # blocked, and the run ended COMPLETED with nothing published -- one wrong click
    # ended the run silently. An unrecognized decision now leaves the state pending, so
    # the bounded loop re-opens the gate (spending one iteration) and records what
    # arrived, both in a variable and in the re-opened draft.
    from common import gate_decision
    decision = gate_decision.resolve_gate_decision({"action": "continue", "feedback": ""})
    assert decision["action"] == "unknown" and decision["requested"] == "continue"
    assert gate_decision.resolve_gate_decision({})["requested"] == "unknown"
    assert gate_decision.resolve_gate_decision({"approved": True})["requested"] == "approve"

    cases = (
        ("pr_review", "review_approval_action", "normalize_review_decision", "review_gate",
         "reviewDecision", None),
    )
    for name, switch_ref, decision_ref, gate_ref, state_key, init_ref in cases:
        workflow = _load(name)
        default = _task(workflow, switch_ref)["defaultCase"]
        assert [t["taskReferenceName"] for t in default] == \
            ["reopen_gate_after_unrecognized_decision"], name
        reopen = default[0]["inputParameters"]
        assert reopen[state_key] == "pending", name
        assert reopen["unrecognizedDecision"] == "${" + decision_ref + ".output.requested}", name
        assert "blocked" not in json.dumps(default), name
        gate = _task(workflow, gate_ref)
        assert gate["inputParameters"]["draft"]["unrecognizedDecision"] == \
            "${workflow.variables.unrecognizedDecision}", name
        initial = _task(workflow, init_ref)["inputParameters"] if init_ref else workflow["variables"]
        assert initial["unrecognizedDecision"] == "", name
        # The loop itself keeps its explicit iteration bound (audit invariant), so
        # a client that only ever sends garbage still ends the run.
        loop = next(t for t in _walk(workflow) if t.get("type") == "DO_WHILE"
                    and any(x["taskReferenceName"] == gate_ref for x in t["loopOver"]))
        assert "['iteration'] <=" in loop["loopCondition"], name

    # A decision still pending once the investigation budget is spent must land
    # on the same terminal state the old default produced, not leak "pending"
    # into publicationState.
    review = _load("pr_review")
    outcome = _task(review, "undecided_review_outcome")
    assert outcome["type"] == "SWITCH" and outcome["expression"] == "decision"
    assert outcome["inputParameters"] == {"decision": "${workflow.variables.reviewDecision}"}
    assert list(outcome["decisionCases"]) == ["pending"] and outcome["defaultCase"] == []
    assert _task(review, "block_undecided_review")["inputParameters"] == \
        {"approvalState": "blocked", "reviewDecision": "blocked", "publishReview": "false"}
    true_case = [t["taskReferenceName"] for t in _task(review, "approve_gate")["decisionCases"]["true"]]
    assert true_case.index("review_investigation_loop") < true_case.index("undecided_review_outcome")

    # The decision workers surface the raw action so the workflow can record it.
    from conductor.client.http.models.task import Task
    from gitops.tasks import review_decision
    for label, worker in (("review_decision", review_decision),):
        task = Task(); task.task_id = "t"; task.workflow_instance_id = "w"
        task.input_data = {"gate": {"action": "continue", "feedback": "", "maxTurns": None}}
        out = worker(task).output_data
        assert out["action"] == "unknown" and out["requested"] == "continue", label
