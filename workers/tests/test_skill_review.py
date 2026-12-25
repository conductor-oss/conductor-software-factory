"""The loop of a required review skill (common/skill_review.py): run after each round, its findings fed to the next
round, stopped when it is clean, settled, not converging or at its cap. On the field validation fix (run
b184d754) a second team-review pass of the fixed code found new blocking issues: one pass is not enough, and a loop
with no stop rule would never end."""
from __future__ import annotations

from common import skill_review as sr


def _f(title, severity="major", file="A.java:10", **kw):
    return {"severity": severity, "title": title, "file": file, "detail": "why", **kw}


def _pass(rnd, *findings, skill="team"):
    return sr.pass_of(rnd, [{"skill": skill, "summary": "", "report": "", "findings": list(findings)}])


def test_a_finding_keeps_its_id_from_pass_to_pass_and_a_line_number_does_not_change_it():
    a = _pass(1, _f("Mask is bypassed", file="M.java:10"))["findings"][0]
    b = _pass(2, _f("mask is  bypassed.", file="M.java:44"))["findings"][0]
    assert a["id"] == b["id"] and a["id"].startswith("finding-")


def test_the_same_finding_from_two_reviews_of_a_round_counts_once_at_its_worst():
    p = _pass(1, _f("X", "minor"), _f("X", "blocking"))
    assert [f["severity"] for f in p["findings"]] == ["blocking"]


def test_no_finding_at_or_above_the_threshold_is_clean():
    d = sr.decide([_pass(1, _f("style", "minor"), _f("name", "nit"))], {})
    assert d["stop"] and d["reason"] == "clean" and d["open"] == []
    # A threshold of blocking lets a major pass; minor and nit never hold the loop, whatever the threshold.
    assert sr.decide([_pass(1, _f("x", "major"))], {}, threshold="blocking")["reason"] == "clean"
    assert sr.decide([_pass(1, _f("x", "minor"))], {}, threshold="minor")["reason"] == "clean"


def test_open_findings_go_on_to_the_next_round():
    d = sr.decide([_pass(1, _f("x", "blocking"), _f("y", "minor"))], {})
    assert not d["stop"] and [f["title"] for f in d["open"]] == ["x"]


def test_every_finding_declined_by_the_lead_is_settled():
    p = _pass(1, _f("x"), _f("y", "blocking"))
    rulings = {f["id"]: {"ruling": "decline", "reason": "out of scope", "round": 1} for f in p["findings"]}
    d = sr.decide([p], rulings)
    assert d["stop"] and d["reason"] == "settled" and [f["id"] for f in d["declined"]] == [f["id"] for f in p["findings"]]


def test_a_declined_finding_that_comes_back_unchanged_does_not_reopen_the_work():
    p1 = _pass(1, _f("Mask is bypassed"))
    fid = p1["findings"][0]["id"]
    rulings = {fid: {"ruling": "decline", "reason": "the API needs it", "round": 1}}
    # Matched by its id, and by the reviewer's `sameAs` when it words it differently.
    assert sr.decide([p1, _pass(2, _f("Mask is bypassed"))], rulings)["reason"] == "settled"
    assert sr.decide([p1, _pass(2, _f("The masker can be bypassed", sameAs=fid))], rulings)["reason"] == "settled"
    # With new evidence it is work again.
    d = sr.decide([p1, _pass(2, _f("Mask is bypassed", newEvidence=True))], rulings)
    assert not d["stop"] and len(d["open"]) == 1


def test_a_count_that_has_not_fallen_for_two_passes_in_a_row_is_not_converging():
    passes = [_pass(1, _f("a"), _f("b")), _pass(2, _f("c"), _f("d")), _pass(3, _f("e"), _f("f"), _f("g"))]
    d = sr.decide(passes, {}, max_passes=5)
    assert d["stop"] and d["reason"] == "not_converging" and len(d["open"]) == 3 and d["counts"] == [2, 2, 3]
    # One pass that did not fall is not yet a trend.
    assert not sr.decide(passes[:2], {}, max_passes=5)["stop"]
    falling = [_pass(1, _f("a"), _f("b"), _f("c")), _pass(2, _f("d"), _f("e")), _pass(3, _f("f"), _f("g"))]
    assert not sr.decide(falling, {}, max_passes=5)["stop"]


def test_a_finding_that_keeps_coming_back_after_it_was_fixed_is_not_converging():
    p1 = _pass(1, _f("leak"), _f("other"))
    fid = p1["findings"][0]["id"]
    fixed = {fid: {"ruling": "fix", "reason": "", "round": 1}}
    assert not sr.decide([p1, _pass(2, _f("leak"))], fixed, max_passes=5)["stop"]  # back once: fixed again
    d = sr.decide([p1, _pass(2, _f("leak")), _pass(3, _f("leak"))], fixed, max_passes=5)
    assert d["stop"] and d["reason"] == "not_converging"


def test_the_pass_cap_stops_the_loop_with_what_is_still_open():
    passes = [_pass(1, _f("a"), _f("b"), _f("c")), _pass(2, _f("d"), _f("e")), _pass(3, _f("f"))]
    d = sr.decide(passes, {})
    assert d["stop"] and d["reason"] == "cap" and [f["title"] for f in d["open"]] == ["f"]
    assert not sr.decide(passes, {}, max_passes=4)["stop"]


def test_a_loop_that_stopped_for_good_stays_stopped():
    passes = [_pass(1, _f("a"), _f("b"), _f("c")), _pass(2, _f("d"), _f("e")), _pass(3, _f("f"))]
    capped = sr.decide(passes, {})
    assert sr.decide(passes + [_pass(4, _f("g"))], {}, stopped=capped["reason"])["reason"] == "cap"
    # Clean is not for good: later work reviewed again can find something.
    assert not sr.decide([_pass(1), _pass(2, _f("new"))], {}, stopped="clean")["stop"]


def test_the_settings_come_from_the_required_skill():
    assert sr.settings([{"name": "t", "required": True, "threshold": "blocking", "maxPasses": "2"}]) == \
        {"threshold": "blocking", "maxPasses": 2}
    assert sr.settings([]) == {"threshold": "major", "maxPasses": 3}


def test_each_personas_findings_are_grouped_from_the_answer_or_read_from_the_saved_report():
    tagged = {"skill": "team", "report": "", "findings": [_f("a", persona="Dale"), _f("b", "nit", persona="Alex")]}
    assert sr.personas(tagged) == [{"persona": "Dale", "findings": [{"severity": "major", "title": "a", "file": "A.java:10"}]},
                                   {"persona": "Alex", "findings": [{"severity": "nit", "title": "b", "file": "A.java:10"}]}]
    report = ("# Team review\n\n## Dale\n1. **BLOCKING** `M.java:12` the mask is bypassed\n2. NIT: naming\n\n"
              "## Alex\nNo findings.\n\n## Cross-persona summary\n- 1 blocking\n")
    got = sr.personas({"skill": "team", "report": report, "findings": [_f("a")]})
    assert got == [{"persona": "Dale", "findings": [
        {"severity": "blocking", "title": "M.java:12 the mask is bypassed", "file": ""},
        {"severity": "nit", "title": "naming", "file": ""}]}, {"persona": "Alex", "findings": []}]


def test_a_line_that_only_names_a_severity_is_not_a_finding():
    report = ("## Dale\n**Dale: no hard reject.** No BLOCKING issues found.\n- the MAJOR risk is in the cache\n"
              "Overall MINOR polish only.\n1. **MAJOR** `C.java:3` the cache is never cleared\n- [MINOR] a name\n")
    got = sr.personas({"skill": "team", "report": report, "findings": [_f("a")]})
    assert got == [{"persona": "Dale", "findings": [
        {"severity": "major", "title": "C.java:3 the cache is never cleared", "file": ""},
        {"severity": "minor", "title": "a name", "file": ""}]}]


def test_the_leads_rulings_are_read_and_the_open_findings_are_a_red_each():
    p = _pass(1, _f("x"), _f("y"))
    ids = [f["id"] for f in p["findings"]]
    got = sr.rulings_of({"findingRulings": [{"id": ids[0], "ruling": "decline", "reason": "no"},
                                            {"id": "finding-unknown", "ruling": "fix", "reason": ""},
                                            {"id": ids[1], "ruling": "maybe", "reason": ""}]}, round_no=1, known=ids)
    assert got == {ids[0]: {"ruling": "decline", "reason": "no", "round": 1}}
    reds = sr.reds(sr.decide([p], got)["open"])
    assert [r["id"] for r in reds] == [ids[1]] and reds[0]["finding"]["title"] == "y"


def test_the_rulings_of_every_round_are_folded_into_one_a_later_round_winning():
    facts = [{"round": 1, "rulings": {"finding-a": {"ruling": "fix", "round": 1}}},
             {"round": 2, "rulings": {"finding-a": {"ruling": "decline", "round": 2},
                                      "finding-b": {"ruling": "fix", "round": 2}}}, {"round": 3}]
    assert sr.rulings(facts) == {"finding-a": {"ruling": "decline", "round": 2}, "finding-b": {"ruling": "fix", "round": 2}}
