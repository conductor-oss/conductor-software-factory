"""Normalizing pr_review's WAIT-gate decision and summarizing its review.

``resolve_gate_decision`` reduces the review gate's WAIT payload to one canonical
``{action, feedback, ...}`` shape (an unrecognized action is reported, never guessed), and
``summarize_review`` is the review-comment summarizer ``pr_review`` needs in two places.
"""

from __future__ import annotations


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _blank(value: object) -> bool:
    return not _text(value).strip()


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _listed(value: object) -> list:
    return value if isinstance(value, list) else []


def usable_review(value: object) -> dict | None:
    """A gate-carried review is only usable when it actually carries a review.

    A WAIT draft assembled from an unresolvable workflow reference arrives as a
    dict of ``None`` values (``{"summary": None, "verdict": None, "comments":
    None}``).  That is truthy, so a plain ``or`` chain would let it shadow the
    stored review and publish a GitHub review with zero inline comments.  Treat
    an all-empty payload as absent so the caller falls through to its fallback.
    """
    review = _mapping(value)
    if not review:
        return None
    if review.get("verdict") is None and review.get("comments") is None \
            and _blank(review.get("summary")):
        return None
    return review


def resolve_gate_decision(gate: object, *, can_investigate: bool = False) -> dict:
    """Reduce a WAIT gate's payload to one action, independent of its shape.

    ``revise`` and ``investigate`` both require non-blank feedback -- an empty
    rationale is treated as though nothing had been requested, so a caller
    cannot silently trigger a repair loop with no instruction to act on.
    ``investigate`` is only legal when the caller says the budget is not spent.
    ``requested`` echoes the action the caller actually sent (``unknown`` when it
    sent none), so a workflow that re-opens its gate after an unrecognised
    decision can record what arrived instead of ending the run as blocked.
    """
    gate = _mapping(gate)
    feedback = str(gate.get("feedback") or "")
    requested = gate.get("action")
    if not isinstance(requested, str) or not requested:
        requested = "approve" if gate.get("approved") is True else "unknown"
    has_feedback = not _blank(feedback)
    if requested == "approve" and gate.get("approved") is True:
        action = "approve"
    elif requested == "investigate" and can_investigate and has_feedback:
        action = "investigate"
    elif requested == "revise" and has_feedback:
        action = "revise"
    elif requested == "stop":
        action = "stop"
    else:
        action = "unknown"
    return {"action": action, "requested": requested, "feedback": feedback, "gate": gate}


def _is_blocking(comment: object) -> bool:
    entry = _mapping(comment)
    return (entry.get("severity") == "blocking"
            and isinstance(entry.get("path"), str) and bool(entry.get("path"))
            and isinstance(entry.get("line"), (int, float)) and not isinstance(entry.get("line"), bool)
            and isinstance(entry.get("body"), str) and not _blank(entry.get("body")))


def summarize_review(review: object) -> dict:
    """Reduce a structured review to blocking comments plus a verdict.

    A clean review is exactly ``LGTM`` / ``approve`` with no comments, per the
    PR review policy; anything with at least one blocking, well-formed comment
    requests changes.
    """
    comments = [comment for comment in _listed(_mapping(review).get("comments"))
               if _is_blocking(comment)]
    clean = not comments
    return {"summary": "LGTM" if clean else "Changes requested.",
            "verdict": "approve" if clean else "request_changes",
            "comments": comments,
            # For the person deciding, never posted: the reviewer's account of the pull request, and its answer to each
            # point of the operator's guidance. Dropping them returned a bare LGTM to five questions (f01f1b69).
            "assessment": str(_mapping(review).get("assessment") or ""),
            "answers": [_answer(a) for a in _listed(_mapping(review).get("answers")) if _mapping(a).get("point")]}


def _answer(value: object) -> dict:
    entry = _mapping(value)
    status = str(entry.get("status") or "")
    return {"point": str(entry.get("point") or ""),
            "status": status if status in ("ok", "concern", "unclear") else "unclear",
            "answer": str(entry.get("answer") or ""),
            "evidence": [str(e) for e in _listed(entry.get("evidence")) if str(e).strip()]}


def review_to_publish(review: object, feedback: str, *, final: bool) -> dict:
    """The Request changes review to post. ``final``: the person edited the review on the console, and it is posted as
    it stands (its summary is their message). Otherwise the draft's summary with the person's note under it."""
    review = _mapping(review)
    summary = str(review.get("summary") or "Changes requested.")
    if not final and not _blank(feedback):
        summary = f"{summary}\n\n---\nReviewer note (changes requested):\n{feedback}"
    return {"summary": summary, "verdict": "request_changes",
            "comments": [c for c in _listed(review.get("comments")) if _is_blocking(c)]}
