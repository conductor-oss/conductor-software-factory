"""The build can hand off a local tree before publication. Only settlement decides delivery."""
from __future__ import annotations

import re


def names(value):
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)) or any(not isinstance(x, str) for x in value):
        raise ValueError("Expected a list of check names")
    return list(dict.fromkeys(x.strip() for x in value if x.strip()))


def contract(inputs, intake):
    """Keep requested proof independent of the permission to publish."""
    target = intake.get("target") or {}
    mode = intake.get("publish") or "none"
    required = names(names(inputs.get("requiredCi") or []) + list(intake.get("failing") or []))
    repair = bool(int(inputs.get("ciRound") or 0) or intake.get("ciFailed")
                  or target.get("kind") == "ci_run" or inputs.get("requireCi") in (True, "true", 1))
    scope = "ci" if required or repair or mode == "pr" else "local" if mode == "none" else "branch"
    return {"scope": scope, "publish": mode, "requiredCi": required,
            "requiredChecks": names(inputs.get("requiredChecks") or []),
            "repository": target.get("repositoryKey", ""), "request": target.get("number") if target.get("kind") == "pull" else None}


def classify_ci(checks, required=()):
    """An applicable required context must positively pass. Unexpected failures still matter."""
    buckets = {c.get("bucket") for c in checks}
    if "pending" in buckets:
        return "pending"
    if buckets & {"fail", "cancel"}:
        return "red"
    if not checks or buckets - {"pass", "skipping"}:
        return "unknown"
    passed = {c["name"] for c in checks if c.get("name") and c.get("bucket") == "pass"}
    if not passed:
        return "skipped"
    if set(required) - passed:
        return "missing"
    return "green"


def _sha(value):
    return bool(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", str(value or "")))


def settle(contract, local, publication, ci, child=None):
    """A repair replaces the candidate, including its verification and publication evidence."""
    scope = contract["scope"]
    head = local.get("head")
    pushed = (publication.get("pushed") or {}).get("head")
    pr = publication.get("pullRequest") or {}
    if pr and isinstance(ci.get("draft"), bool):
        pr = {**pr, "draft": ci["draft"]}
    required = contract.get("requiredCi", [])
    evidence = {"contract": contract, "localHead": head, "publishedHead": pushed, "ci": ci.get("state"),
                "pullRequest": pr, "passedCi": sorted({c["name"] for c in ci.get("checks") or []
                                                       if c.get("bucket") == "pass" and c.get("name")}),
                "checks": local.get("passedChecks") or []}

    def result(problem="", **extra):
        return {**evidence, **extra, "delivered": not problem,
                "verdict": "INCOMPLETE" if problem else "DELIVERED", "reason": problem}

    if local.get("delivered") is not True or not _sha(head):
        return result(local.get("reason") or "Local verification incomplete")
    if set(contract.get("requiredChecks", [])) - set(evidence["checks"]):
        return result("Required local check missing")
    if scope == "local":
        return result()
    if contract["publish"] == "none" or publication.get("published") is not True or not _sha(pushed):
        return result("Publication required but no authorized revision was published")
    if publication.get("sourceHead") != head:
        return result("Published revision is not bound to the verified local commit")
    if scope == "branch":
        return result()
    if not pr.get("number") or not pr.get("url") or pr.get("head") != pushed:
        return result("No change request for the published commit")
    from . import links
    try:
        ref = links.parse(pr["url"])
    except links.LinkError:
        return result("Change request identity unavailable")
    if ref.kind != "pull" or ref.key != contract["repository"] or ref.number != pr["number"]:
        return result("Repository or change request identity changed")
    if contract.get("request") and pr["number"] != contract["request"]:
        return result("Change request identity changed")
    if ci.get("next") == "followup":
        latest = (child or {}).get("delivery") or {}
        if (ci.get("state") != "red" or ci.get("head") != pushed or latest.get("delivered") is not True
                or latest.get("verdict") != "DELIVERED"):
            return result(latest.get("reason") or "CI repair has no verified result")
        if (latest.get("contract", {}).get("scope") != "ci" or not _sha(latest.get("localHead"))
                or latest.get("contract", {}).get("repository") != contract.get("repository")
                or latest.get("pullRequest", {}).get("url") != pr["url"]
                or latest.get("ci") != "green" or not latest.get("passedCi")
                or not _sha(latest.get("publishedHead"))
                or latest["pullRequest"].get("head") != latest["publishedHead"]
                or (set(required) | set(ci.get("failing") or [])) - set(latest["passedCi"])
                or set(contract.get("requiredChecks", [])) - set(latest.get("checks", []))):
            return result("Repair evidence does not cover this request")
        return {**latest, "contract": contract}
    if ci.get("head") != pushed or ci.get("state") != "green" or classify_ci(ci.get("checks") or [], required) != "green":
        return result(ci.get("reason") or "No successful CI evidence for the published revision")
    return result()
