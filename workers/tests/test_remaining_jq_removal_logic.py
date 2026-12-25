
from __future__ import annotations

import pytest

from common import gate_decision, pr_review

JUNK = (None, "", "  ", 0, True, [], {}, "a string", [None], {"nested": 1})


# --- gate_decision -------------------------------------------------------------

@pytest.mark.parametrize("value", JUNK)
def test_gate_decision_never_raises(value):
    result = gate_decision.resolve_gate_decision(value, can_investigate=bool(value))
    assert result["action"] in {"approve", "investigate", "revise", "stop", "unknown"}
    assert gate_decision.summarize_review(value)["verdict"] in {"approve", "request_changes"}


def test_gate_decision_requires_approved_flag_alongside_the_approve_action():
    assert gate_decision.resolve_gate_decision(
        {"action": "approve", "approved": True})["action"] == "approve"
    assert gate_decision.resolve_gate_decision(
        {"action": "approve", "approved": False})["action"] == "unknown"


def test_gate_decision_treats_blank_feedback_as_no_request():
    assert gate_decision.resolve_gate_decision({"action": "revise", "feedback": "  "})["action"] == "unknown"
    assert gate_decision.resolve_gate_decision({"action": "revise", "feedback": "fix x"})["action"] == "revise"


def test_gate_decision_investigate_requires_budget_and_feedback():
    assert gate_decision.resolve_gate_decision(
        {"action": "investigate", "feedback": "why?"}, can_investigate=False)["action"] == "unknown"
    assert gate_decision.resolve_gate_decision(
        {"action": "investigate", "feedback": "why?"}, can_investigate=True)["action"] == "investigate"


def test_gate_decision_infers_approve_from_the_approved_flag_alone():
    assert gate_decision.resolve_gate_decision({"approved": True})["action"] == "approve"
    assert gate_decision.resolve_gate_decision({"approved": False})["action"] == "unknown"


def test_summarize_review_is_clean_only_with_zero_blocking_comments():
    assert gate_decision.summarize_review({"comments": []})["verdict"] == "approve"
    assert gate_decision.summarize_review(
        {"comments": [{"severity": "blocking", "path": "a.py", "line": 1, "body": "fix"}]}
    )["verdict"] == "request_changes"
    # A comment missing any required field is not a blocking comment.
    assert gate_decision.summarize_review(
        {"comments": [{"severity": "blocking", "path": "a.py", "line": 1, "body": "  "}]}
    )["verdict"] == "approve"


# --- pr_reply --------------------------------------------------------------


# --- pr_review ---------------------------------------------------------------

@pytest.mark.parametrize("value", JUNK)
def test_normalize_investigation_never_raises(value):
    result = pr_review.normalize_investigation(
        structured=value, status=value, error=value, session_id=value, prior_session_id=value,
        question=value, prior_review=value, history=value, prior_tokens=value, tokens=value,
        prior_cost=value, cost=value)
    assert "answer" in result and "review" in result


def test_investigation_keeps_the_prior_session_when_none_is_returned():
    result = pr_review.normalize_investigation(
        structured={"answer": "ok"}, status="success", error="", session_id=None,
        prior_session_id="s-1", question="q", prior_review={}, history=[],
        prior_tokens=0, tokens=1, prior_cost=0, cost=0.1)
    assert result["sessionId"] == "s-1"


# --- publish_salvage -----------------------------------------------------------


# --- feature_campaign -----------------------------------------------------------


# --- openspec_artifact_drain -----------------------------------------------------


# --- code_subtask -----------------------------------------------------------


# --- openspec_development / openspec_generate_artifact --------------------------




def test_a_summarized_review_keeps_the_reviewers_answers_to_each_point_and_its_assessment():
    review = gate_decision.summarize_review({
        "comments": [], "assessment": "Adds an MCP server; read the tool registry.",
        "answers": [{"point": "schema-less workflows", "status": "concern", "answer": "No schema means no args.",
                     "evidence": ["ai/WorkflowToolSource.java:88"]},
                    {"point": "", "status": "ok"}, {"point": "agent ease", "status": "maybe"}]})
    assert review["summary"] == "LGTM" and review["assessment"].startswith("Adds")
    assert [(a["point"], a["status"]) for a in review["answers"]] == [("schema-less workflows", "concern"),
                                                                      ("agent ease", "unclear")]
    assert review["answers"][0]["evidence"] == ["ai/WorkflowToolSource.java:88"]
