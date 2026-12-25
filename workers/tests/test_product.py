"""Product (common/product.py, swarm/product.py, workflows/product.json): a team that decides what should be built
and why, and hands it over in a `product/` folder. It builds nothing and tests nothing. These tests guard its rules and
its wiring; whether it works is shown by a live product run, never by them."""
from __future__ import annotations

import json
import os

from common import git, product

WORKFLOWS = os.path.join(os.path.dirname(__file__), "..", "workflows")


def _ev(**kw):
    base = {"summary": "s", "domain": "crm", "kind": "ui", "brief": "", "bar": [], "decisions": [], "roadmap": [],
            "stop": False, "stopReason": "", "next": []}
    return {**base, **kw}


NEXT = [{"id": "walk", "title": "Walk the mocks", "lens": "persona", "brief": "b", "dependsOn": []}]


def test_the_lead_hands_over_when_it_says_the_product_is_ready():
    out = product.decide(_ev(stop=True, stopReason="the mocks walk every journey"), round_no=1, max_rounds=3,
                         ceiling=40, spent=10)
    assert out == {"stop": True, "why": "the mocks walk every journey"}


def test_another_round_runs_while_rounds_and_money_are_left():
    assert product.decide(_ev(next=NEXT), round_no=1, max_rounds=3, ceiling=40, spent=10) == \
        {"stop": False, "why": "another round: the lead chartered more work"}


def test_the_run_hands_over_at_its_last_round_or_when_the_money_is_gone():
    assert "round 3 of at most 3" in product.decide(_ev(next=NEXT), round_no=3, max_rounds=3, ceiling=40, spent=10)["why"]
    assert "$2.00 is left of $40.00" in product.decide(_ev(next=NEXT), round_no=1, max_rounds=3, ceiling=40, spent=38)["why"]
    assert product.decide(_ev(), round_no=1, max_rounds=3, ceiling=40, spent=10)["stop"]      # nothing chartered


def test_what_the_person_reopened_is_chartered_again_and_done_before_hand_over_unless_the_money_is_gone():
    """Product run a2928fe4: the person reopened two items at minute 181; it handed over DELIVERED at round 3 of 3
    with $49 left and both still reopened."""
    from common import team_board
    board = {"items": {
        "scene-frames": {"id": "scene-frames", "state": "reopened", "by": "human:p@x.io", "kind": "product-design",
                         "title": "Remock the scenes", "description": "the decisive scenes"},
        "walk": {"id": "walk", "state": "reopened", "by": "harness", "kind": "product-persona"},
        "done": {"id": "done", "state": "done", "by": "human:p@x.io", "kind": "product-design"}},
        "directives": [{"target": "scene-frames", "by": "human:p@x.io", "text": "REAL people"},
                       {"target": "scene-frames", "by": "implementer:x", "text": "an agent's question"}]}
    owed = team_board.reopened_by_people(board, humans={"p@x.io"})
    assert [(x["id"], x["asks"]) for x in owed] == [("scene-frames", ["REAL people"])]
    again = product.reopened_charters(owed, chartered=set(), origin="reopened-3")
    assert [(x["id"], x["lens"]) for x in again] == [("scene-frames", "design")]
    assert again[0]["brief"].startswith("The person reopened this and asked: REAL people") and "decisive" in again[0]["brief"]
    assert product.reopened_charters(owed, chartered={"scene-frames"}, origin="r") == []     # the lead chartered it
    stopped = _ev(stop=True, stopReason="final round")
    assert product.decide(stopped, round_no=3, max_rounds=3, ceiling=100, spent=51, owed=["scene-frames"])["stop"] is False
    assert product.decide(stopped, round_no=3, max_rounds=3, ceiling=100, spent=98, owed=["scene-frames"])["stop"] is True
    loop = next(t for t in json.load(open(os.path.join(WORKFLOWS, "product.json")))["tasks"] if t["type"] == "DO_WHILE")
    assert "max_rounds" not in loop["loopCondition"]                       # the rounds are product.decide's


def test_a_round_pays_each_lens_and_its_skeptic_and_holds_back_at_most_one_more_rounds_share():
    """Product run 6658551b: $0.58 a session cut a skeptic off mid-answer. Product run 0bdcf220: a third of $40 for
    its only round, $1 a lens, and $28 kept for two rounds that never ran."""
    assert product.round_ceiling(0, 40, 3) == 20.0
    assert product.round_ceiling(0, 100, 3, lenses=8) == 50.0
    assert product.round_ceiling(0, 40, 3, lenses=12) == 24.0
    assert product.round_ceiling(30, 40, 1, lenses=8) == 40.0                     # never past what is left


def test_every_charter_the_lead_planned_is_kept_whatever_the_budget():
    """Product run 992e6318 ($30 over three rounds) kept 4 of 8 charters and handed over no mocks."""
    plan = {"charters": [{"id": f"c{n}", "title": "t", "lens": "design", "brief": "b", "dependsOn": []} for n in range(8)]}
    assert len(product.charters(plan, origin="plan")) == 8


def test_a_leads_charters_become_product_items_with_their_own_folder_and_dependencies_inside_the_set():
    items = product.charters({"charters": [
        {"id": "Who it is for", "title": "Users", "lens": "research", "brief": "b", "dependsOn": []},
        {"id": "sketch", "title": "Mocks", "lens": "design", "brief": "b", "dependsOn": ["who-it-is-for", "ghost"]},
        {"id": "sketch", "title": "dup", "lens": "design", "brief": "b", "dependsOn": []},
        {"id": "x", "title": "bad lens", "lens": "astrology", "brief": "b", "dependsOn": []}]}, origin="plan")
    assert [i["id"] for i in items] == ["who-it-is-for", "sketch", "x"]
    assert items[1]["dependsOn"] == ["who-it-is-for"] and items[1]["owns"] == ["product/research/sketch"]
    assert all(i["flow"] == "product" and i["kind"].startswith("product-") for i in items)
    assert items[2]["lens"] == "research"


def test_a_lens_gets_its_prompts_web_search_the_principles_and_is_told_it_builds_and_tests_nothing():
    prep = product.prep({"id": "use", "lens": "persona"}, review_top=3)
    assert prep["templateKey"] == "product_work" and prep["reviewTemplateKey"] == "product_challenge"
    assert prep["web"] is True and "reviewRung" not in prep  # the skeptic's rung comes from the review ladder
    assert "First principles" in prep["itemGuide"] and "First principles" in prep["reviewFocus"]
    assert "You build nothing and test nothing" in prep["itemGuide"] and "product/" in prep["itemGuide"]


def test_the_hand_over_is_markdown_and_mocks_in_the_product_folder(tmp_path):
    work = str(tmp_path)
    os.makedirs(os.path.join(work, product.UX, "screens"))
    open(os.path.join(work, product.UX, "screens", "today.png"), "wb").write(b"\x89PNG")
    product.write_text(work, product.BAR, product.bar_md([{"id": "log-call", "title": "Log a call", "persona": "rep",
                                                           "steps": "1. open 2. log", "threshold": "under 60 s"}]))
    product.write_text(work, product.ROADMAP, product.roadmap_md(
        [{"title": "The 0-to-1 CRM", "request": "Build the Today queue.", "why": "moves log-call", "size": "medium"}],
        request="a CRM"))
    readme = product.render_readme(work, request="a CRM", why="ready", spent=12, ceiling=40)
    assert "**Threshold:** under 60 s" in product.read_text(work, product.BAR)
    assert "## 1. The 0-to-1 CRM (medium)" in readme and "![today.png](ux/screens/today.png)" in readme
    assert product.screens(work) == ["product/ux/screens/today.png"]


def test_the_mocks_come_first_and_the_plans_domain_is_kept(tmp_path):
    """Product run d46a17d3: research screenshots crowded the mocks out, and the lead's phrase replaced "crm"."""
    work = str(tmp_path)
    for n in range(70):
        product.write_text(work, f"{product.RESEARCH}/r/a{n:02}.png", "x")
    product.write_text(work, f"{product.UX}/screens/today.png", "x")
    assert product.screens(work)[0] == "product/ux/screens/today.png"
    assert product.write_domain(work, "crm") == "crm"
    assert product.write_domain(work, "CRM for relationship-led B2B service teams", keep=True) == "crm"
    assert product.read_text(work, product.DOMAIN).strip() == "crm"


def test_every_round_appends_its_decisions_to_the_log(tmp_path):
    work = str(tmp_path)
    ev = _ev(decisions=[{"finding": "f1", "title": "Today queue", "taken": True, "why": "the core job"},
                        {"finding": "f2", "title": "Dark mode", "taken": False, "why": "no job needs it"}])
    product.record_decisions(work, 1, ev, {"stop": True, "why": "ready"})
    text = product.read_text(work, product.DECISIONS)
    assert text.startswith("# Decision log") and "TAKEN `f1`" in text and "REJECTED `f2`" in text


def test_the_workflow_runs_rounds_of_lenses_and_a_lead_and_starts_no_build_and_no_qa():
    raw = open(os.path.join(WORKFLOWS, "product.json")).read()
    wf = json.loads(raw)
    assert [t["taskReferenceName"] for t in wf["tasks"]] == ["model_policy", "intake", "memory_read", "setup", "plan",
                                                             "prepare", "seed_round", "rounds", "finish", "retrospective"]
    assert wf["tasks"][3]["inputParameters"]["flow"] == "product" and wf["failureWorkflow"] == "run_retrospective"
    loop = [t["taskReferenceName"] for t in wf["tasks"][7]["loopOver"]]
    assert loop == ["dispatch", "work", "work_join", "fold", "evaluate", "decide", "permissions", "next"]
    assert '"SUB_WORKFLOW"' not in raw and '"name": "qa"' not in raw and '"name": "swarm"' not in raw
    assert wf["tasks"][7]["loopOver"][4]["inputParameters"]["web"] is True and wf["tasks"][4]["inputParameters"]["web"] is True


def test_a_round_commits_only_the_product_folder_and_puts_back_what_a_lens_touched_outside_it(tmp_path):
    from swarm import product as product_tasks
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    open(os.path.join(work, "app.js"), "w").write("console.log(1)\n")
    git.git(work, "add", "app.js")
    git.git(work, "commit", "-q", "-m", "the product as it is")
    product.write_text(work, product.BRIEF, "# brief")
    product_tasks.commit_product(work, "product: brief")
    open(os.path.join(work, "app.js"), "a").write("// a lens edited the product\n")
    open(os.path.join(work, "stray.txt"), "w").write("a lens wrote outside the product folder\n")
    product.write_text(work, product.DECISIONS, "# log")
    put_back = product_tasks.tidy(work)
    assert "app.js" in put_back and not os.path.exists(os.path.join(work, "stray.txt"))
    product_tasks.commit_product(work, "product: round 1")
    assert git.git(work, "show", "--name-only", "--format=", "HEAD").stdout.split() == ["product/decisions.md"]
    assert open(os.path.join(work, "app.js")).read() == "console.log(1)\n"


def test_mocks_are_handed_over_as_png_images_and_html_is_moved_out(tmp_path):
    """The operator's rule (2026-11-25): mocks are PNG files, never HTML. The design's tokens stay as CSS."""
    import os
    from common import product
    work = str(tmp_path)
    for rel, text in {"product/ux/index.html": "<html></html>", "product/ux/app.js": "x()",
                      "product/ux/screens/01-inbox.png": "png", "product/ux/tokens.css": ":root{--a:#fff}",
                      "product/ux/data/writers.json": "[]", "product/research/notes.html": "<p>",
                      "product/research/gen.py": "print(1)"}.items():
        os.makedirs(os.path.dirname(os.path.join(work, rel)), exist_ok=True)
        open(os.path.join(work, rel), "w").write(text)
    moved = product.move_html_mocks(work)
    assert moved == ["product/research/notes.html", "product/ux/app.js", "product/ux/index.html"]
    for rel in ("product/ux/screens/01-inbox.png", "product/ux/tokens.css", "product/ux/data/writers.json",
                "product/research/gen.py"):
        assert os.path.isfile(os.path.join(work, rel))
    assert os.path.isfile(os.path.join(work, product.MOCK_SOURCES, "product/ux/index.html"))


def test_mocks_follow_the_runs_ux_theme_material_3_by_default():
    """The operator's rule (2026-11-25): with no design system named, the product's experience is Material Design 3; a
    chosen theme or the app template's comes first. Either way it is the theme in .ux-theme/."""
    from common import product, ux_themes
    design = product.LENS_GUIDE["design"]
    assert "`.ux-theme/`" in design and "Material 3" in design and "`.ux-theme/web/tokens.css`" in design
    assert ux_themes.DEFAULT == "material-3" and "material-3" in ux_themes.catalog()


REVIEW = {"verdict": "ready-with-fixes", "summary": "Most journeys work; adding a habit twice is not caught.",
          "journeys": [{"id": "J1", "title": "Add a habit", "status": "pass", "evidence": "3 s, 2 steps"},
                       {"id": "J2", "title": "Check off today", "status": "fail", "evidence": "the streak stays at 0"}],
          "findings": [{"title": "Duplicate habits", "area": "functional", "severity": "major", "expected": "refused",
                        "actual": "saved twice", "evidence": "POST /api/habits twice", "fix": "reject a duplicate name"},
                       {"title": "Low contrast on muted text", "area": "ui", "severity": "minor", "expected": "4.5:1",
                        "actual": "3.1:1", "evidence": "screens/today.png", "fix": "use --color-text-muted"}]}


def test_a_product_review_reports_its_journeys_and_findings_and_becomes_a_fix_request():
    text = product.review_md(REVIEW)
    assert "**Verdict:** ready-with-fixes" in text and "| J2: Check off today | fail |" in text
    assert text.index("Duplicate habits") < text.index("Low contrast")          # worst first
    fix = product.fix_request(REVIEW, "abcdef1234")
    assert fix.startswith(product.FIX_REQUEST) and "J2 Check off today: fail" in fix
    assert "[medium impact, major, functional] Duplicate habits" in fix
    assert product.fix_request({"verdict": "ready", "journeys": [], "findings": []}, "r") == ""


def test_a_product_review_judges_the_whole_product_in_one_wave_and_its_lenses_may_exercise_it():
    from swarm import product as product_tasks
    items = product.charters({"charters": product_tasks.REVIEW_CHARTERS}, origin="plan")
    assert [i["lens"] for i in items] == ["functional", "narrative", "usability", "rendering", "ui-review", "coherence",
                                          "design-code", "api-review"]
    assert all(not i["dependsOn"] for i in items)
    by = {i["lens"]: i for i in items}
    assert "never change the product's own code" in product.item_guide(by["functional"])
    assert "test nothing" not in product.item_guide(by["coherence"]) and "test nothing" in product.item_guide(by["usability"])
    assert "REDLINE" in product.item_guide(by["coherence"]) and "REDLINE" not in product.item_guide(by["functional"])


def test_a_review_opens_with_its_top_three_ranks_findings_by_impact_and_shows_the_last_reviews_scores(tmp_path):
    work = str(tmp_path)
    review = {**REVIEW, "narrative": "Reads as a habit tracker within 10 s.",
              "topThree": [{"title": "Delete has no visible label", "why": "users cannot find it",
                            "evidence": "shots/delete.png", "redline": "product/research/coherence/redline-f1.png"}],
              "scorecard": [{"dimension": "coherence", "score": 3, "why": "two button styles"}],
              "recheck": [],
              "findings": [{**REVIEW["findings"][1], "impact": "high", "redline": ""},
                           {**REVIEW["findings"][0], "impact": "low", "redline": ""}]}
    assert product.record_review(work, "run-1", {**review, "scorecard": [{"dimension": "coherence", "score": 2}]}) == {}
    previous = product.record_review(work, "run-2", review)
    assert previous["run"] == "run-1" and previous["scorecard"] == {"coherence": 2}
    assert [h["run"] for h in product.read_history(work)] == ["run-1", "run-2"]
    text = product.review_md(review, previous=previous)
    assert text.index("The three changes") < text.index("Scorecard") < text.index("## Findings")
    assert "![redline-f1.png](research/coherence/redline-f1.png)" in text
    assert "| coherence | 3 | 2 | two button styles |" in text
    assert text.index("Low contrast") < text.index("Duplicate habits")          # the main path's cosmetic flaw first
    assert product.fix_request(review, "run-2").index("Delete has no visible label") < \
        product.fix_request(review, "run-2").index("Low contrast")


def test_a_product_review_round_writes_the_review_and_never_rewrites_the_spec_it_judges_by(tmp_path, monkeypatch,
                                                                                          fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm import product as product_tasks
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    product.write_text(work, product.BAR, "# The bar\n\nJ1, J2")
    product_tasks.commit_product(work, "product: the bar")
    ev = {"summary": "reviewed", "domain": "habits", "kind": "ui", "brief": "a new brief", "bar": [{"id": "X"}],
          "decisions": [], "roadmap": [{"title": "t", "request": "r", "why": "w", "size": "small"}], "stop": True,
          "stopReason": "review complete", "next": [], "review": REVIEW}
    out = product_tasks.product_round(fake_task_input(workdir=work, runId="review-1", round=1, maxRounds=1, ceilingUsd=10,
                                                      review=True, evaluation={"structured": ev})).output_data
    assert out["verdict"] == "REVIEWED" and out["fixRequest"].startswith(product.FIX_REQUEST)
    assert "Duplicate habits" in product.read_text(work, product.REVIEW_MD)
    assert product.read_text(work, product.BAR).strip() == "# The bar\n\nJ1, J2"
    assert not product.read_text(work, product.BRIEF) and not product.read_text(work, product.ROADMAP)


def test_a_review_turns_a_lens_that_makes_into_the_lens_that_judges():
    """Product review 2195ba36 chartered its UI review as `design` and its API review as `technical`."""
    items = product.charters({"charters": [{"id": "ui", "title": "t", "lens": "design", "brief": "b", "dependsOn": []},
                                           {"id": "api", "title": "t", "lens": "technical", "brief": "b", "dependsOn": []},
                                           {"id": "walk", "title": "t", "lens": "persona", "brief": "b", "dependsOn": []}]},
                             origin="plan")
    assert [product.as_review(i)["lens"] for i in items] == ["ui-review", "api-review", "persona"]


def test_a_skeptic_is_right_when_the_lead_decides_its_findings_as_it_judged_them():
    findings = [{"id": "f1", "kept": True}, {"id": "f2", "kept": False}]
    assert product.skeptic_held(findings, [{"finding": "f1", "taken": True}]) is True
    assert product.skeptic_held(findings, [{"finding": "f2", "taken": True}]) is False  # the lead overruled a drop
    assert product.skeptic_held(findings, [{"finding": "f1", "taken": False}]) is False
    assert product.skeptic_held(findings, []) is None


def test_the_product_workflow_plans_with_the_one_plan_schema_so_every_lens_can_be_chartered():
    """The workflow's plan task held its own copy of the plan schema, and its lens list fell behind: product review
    3731fc33's lead planned narrative, design-code, rendering and benchmark charters and could only label them
    research, technical and usability, so the first look was not blind and the design-code charter got the API guide."""
    import json
    wf = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "product.json")))

    def tasks(ts):
        for t in ts:
            yield t
            for k in ("loopOver", "defaultCase"):
                yield from tasks(t.get(k) or [])
            for v in (t.get("decisionCases") or {}).values():
                yield from tasks(v)
            for f in t.get("forkTasks") or []:
                yield from tasks(f)
    plan = next(t for t in tasks(wf["tasks"]) if t["taskReferenceName"] == "plan")
    assert plan["inputParameters"]["schema"] == product.PLAN_SCHEMA
    assert set(product.REVIEW_LENSES + product.DEEP_LENSES) <= set(product.PLAN_SCHEMA["properties"]["charters"]["items"]["properties"]["lens"]["enum"])


def test_a_product_thinking_lens_goes_deep_and_its_skeptic_judges_evidence_not_ambition():
    guide = product.item_guide({"id": "bet", "lens": "vision"})
    assert "THE BET" in guide and "GO DEEP" in guide
    assert "GO DEEP" not in product.item_guide({"id": "walk", "lens": "persona"})
    assert "twenty or more sources" in product.item_guide({"id": "landscape", "lens": "market"})
    assert "never the ambition" in product.challenge_focus({"lens": "vision"})


def test_a_hand_over_commits_no_generated_file_over_its_size_limit(tmp_path):
    from swarm import product as product_tasks
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, "product", "sample"))
    open(os.path.join(work, "product", "sample", "generate.py"), "w").write("print('ticks')\n")
    open(os.path.join(work, "product", "sample", "ticks.json"), "w").write("[" + "0," * 1_200_000 + "0]")
    product_tasks.commit_product(work, "hand-over")
    tracked = git.git(work, "ls-files").stdout.split()
    assert "product/sample/generate.py" in tracked and "product/sample/ticks.json" not in tracked
    assert "/sample/ticks.json" in open(os.path.join(work, "product", ".gitignore")).read()
    assert os.path.isfile(os.path.join(work, "product", "sample", "ticks.json"))
    product_tasks.commit_product(work, "again")
    assert open(os.path.join(work, "product", ".gitignore")).read().count("/sample/ticks.json") == 1


def test_a_journey_is_one_journey_however_its_id_is_spelled_at_every_hand_over(tmp_path):
    """Product run 01f49bdf: the screens said J01 (the prompt's own example), the bar said J1, and the hand-over was
    held a round for fifteen problems of which one was real."""
    from common import product as P
    assert P.journey_id("J01") == P.journey_id("j1") == P.journey_id("J1") == "J1"
    assert P.journey_id("J10") == "J10" and P.journey_id("J010") == "J10"
    assert P.journey_named("participant ... (J03 sign in)", "J3") and not P.journey_named("J31", "J3")
    work = str(tmp_path)
    os.makedirs(os.path.join(work, P.SCREENS))
    with open(os.path.join(work, P.SCREENS, "01-list.html"), "w") as fh:
        fh.write('<html data-journey="J01 J02"><body class="ui-app"></body></html>')
    with open(os.path.join(work, P.JOURNEYS_JSON), "w") as fh:
        json.dump([{"id": "J1"}, {"id": "J2"}, {"id": "J3"}], fh)
    with open(os.path.join(work, P.ROADMAP_JSON), "w") as fh:
        json.dump([{"id": "step-1", "title": "list", "journeys": ["J01", "J3"]}], fh)
    assert P.contract_problems(work) == ['journey J3 has no screen (a screen names its journeys: <html data-journey="J3">)']


def test_a_product_run_out_of_rounds_with_a_screen_problem_asks_for_more_and_ends_only_on_no(tmp_path, monkeypatch,
                                                                                             fake_task_input):
    """Rule #1, the work always completes: product run bf20759d ended INCOMPLETE at its last round with a screen problem
    it had handed out twice and never got built (2026-12-04)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import permissions
    from swarm import product as product_tasks
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    monkeypatch.setattr(product, "mock_problems", lambda w: ["journey G has no screen"])
    monkeypatch.setattr(product, "compile_screens", lambda w: {"rendered": [], "reused": [], "problems": []})
    ev = {"summary": "settled", "domain": "alarm", "brief": "b", "bar": [{"id": "G"}], "decisions": [],
          "roadmap": [{"title": "t", "request": "r", "why": "w", "size": "small"}], "stop": True, "stopReason": "done", "next": []}
    def last_round():
        return product_tasks.product_round(fake_task_input(workdir=work, runId="prod-1", round=3, maxRounds=3, ceilingUsd=100,
                                                           evaluation={"structured": ev})).output_data
    out = last_round()
    assert out["stop"] is False and "asked an approver for more rounds" in out["why"]
    assert [x["id"] for x in out["items"]] == ["screens-contract"]
    (req,) = [r for r in permissions.requests("prod-1").values() if r["kind"] == "rounds"]
    assert "screen problem(s) still to fix" in req["why"]   # the mock one and the contract's own
    # The approver's no ends it, without delivering.
    permissions.decide("prod-1", req["id"], "deny", by="human:approver")
    out = last_round()
    assert out["stop"] is True and out["verdict"] == "INCOMPLETE"
