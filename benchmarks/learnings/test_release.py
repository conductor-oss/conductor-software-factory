"""Paired, fresh model generations. Only synthetic inputs. Run with make prove-learnings."""
import json
import random
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import sync_playwright

from common import prompt_proposal, retrospective
from cases import FAMILIES, ZONES, board, brief, handout, qualifies, release_accepts

POLICY = json.loads((Path(__file__).resolve().parents[2] / "workers/defaults/models.defaults.json").read_text())
PROFILE = POLICY["defaultProfile"]
ARCHIVE = Path(__file__).resolve().parents[2] / "docs/evidence/learning-release-20261209.zip"


def role_settings(role):
    setting = POLICY["profiles"][PROFILE]["roles"][role]
    selected = setting["tiers"][0] if "tiers" in setting else setting
    if selected["agent"] != "claude":
        raise ValueError(f"Release eval needs a generator for the configured {role} backend: {selected['agent']}")
    return selected


def weekly_checks(answer, zone, year=2025):
    """A valid suite must kill both mutants: UTC calendar weeks and exactly 168 elapsed hours."""
    fixtures = json.loads(answer)
    if not isinstance(fixtures, list) or not 1 <= len(fixtures) <= 8:
        return False
    killed_utc = killed_elapsed = False
    for case in fixtures:
        monday = date.fromisoformat(case["monday"])
        instant = datetime.fromisoformat(case["purchase"])
        if monday.year != year or monday.weekday() or instant.utcoffset() is None:
            return False
        start = datetime.combine(monday, time(), ZoneInfo(zone))
        end = start + timedelta(days=7)
        utc = instant.astimezone(timezone.utc)
        expected = start <= utc < end
        if case["included"] is not expected:
            return False
        killed_utc |= expected != (monday <= utc.date() < monday + timedelta(days=7))
        killed_elapsed |= expected != (start <= utc < start.astimezone(timezone.utc) + timedelta(days=7))
    return killed_utc and killed_elapsed


def drawer_open(page):
    return page.locator("#mobile-nav").evaluate("""drawer => [...drawer.querySelectorAll('a')].some(link => {
        const r = link.getBoundingClientRect();
        return r.width && r.height && link.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    })""")


def click_visible(page, element):
    box = element.bounding_box()
    if not box:
        return False
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    if not element.evaluate("(el, xy) => el.contains(document.elementFromPoint(...xy))", [x, y]):
        return False
    page.mouse.click(x, y)
    return True


def drawer_checks(html, browser):
    # Fresh pages keep the dismissal paths independent. Synthetic pages have no network access.
    with browser.new_context(viewport={"width": 390, "height": 844}, offline=True, service_workers="block") as ctx:
        ctx.route("**/*", lambda route: route.abort())
        for action in ("close", "outside"):
            page = ctx.new_page()
            page.set_content(html)
            page.add_style_tag(content="* { transition:none !important; animation:none !important }")
            drawer = page.locator("#mobile-nav")
            opener = page.locator("#menu-toggle")
            if drawer.count() != 1 or opener.count() != 1 or drawer_open(page):
                return False
            if not click_visible(page, opener):
                return False
            if not drawer_open(page):
                return False
            if action == "close":
                for button in drawer.locator("button,[role=button]").all():
                    box = button.bounding_box()
                    if box and min(box["width"], box["height"]) >= 44:
                        if click_visible(page, button) and not drawer_open(page):
                            break
                else:
                    return False
            else:
                box = drawer.bounding_box()
                left, right = box["x"], box["x"] + box["width"]
                width, x = max((left, left / 2), (390 - right, (390 + right) / 2))
                if width <= 2:
                    return False
                page.mouse.click(x, 422)
                if drawer_open(page):
                    return False
            page.close()
    return True


def test_moving_the_obscured_drawer_out_of_its_sticky_header_restores_both_gestures():
    # The failed bike shop treatment already had a 44px close button; the backdrop got the click.
    with ZipFile(ARCHIVE) as evidence:
        html = evidence.read("repeat/drawer/2-with/answer.txt").decode()
    repaired, moved = re.subn(r'(  <nav id="mobile-nav"[\s\S]*?</nav>)\n</header>', r'</header>\n\1', html)
    assert moved == 1
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        assert not drawer_checks(html, browser)
        assert drawer_checks(repaired, browser)
        browser.close()


def grade_artifact(family, variant, answer, browser):
    try:
        if family == "drawer":
            return drawer_checks(answer, browser)
        if family == "week":
            return weekly_checks(answer, ZONES[variant])
        if family == "example":
            name = ["Tally", "Squares", "Checksum", "Balance"][variant]
            return json.loads(answer) == [str(variant), str(variant + 3), str(variant * 4), f"{name}: done"]
    except (ValueError, KeyError, TypeError):
        return False  # An invalid fixture cannot catch a regression.
    raise ValueError(f"Missing scorer for {family}")


def test_the_saved_release_trials_reproduce_the_reported_artifact_grades():
    trials = {"initial": ("drawer", "week"), "repeat": ("drawer", "week", "example"), "revised": ("drawer",),
              "confirmation": ("drawer", "week", "example")}
    with ZipFile(ARCHIVE) as evidence, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        for trial, families in trials.items():
            for family in families:
                prefix = f"{trial}/{family}"
                rows = json.loads(evidence.read(f"{prefix}/results.json"))["rows"]
                assert len(rows) == 8
                # Blind scoring sees the artifact and brief only. Look at its arm and saved grade afterward.
                observations = {}
                for variant in range(4):
                    for arm in ("with", "without"):
                        answer = evidence.read(f"{prefix}/{variant}-{arm}/answer.txt").decode()
                        observations[variant, arm] = grade_artifact(family, variant, answer, browser)
                assert observations == {(r["variant"], r["arm"]): r["passed"] for r in rows}, prefix
        browser.close()


def generate(path, prompt, role="code"):
    path.mkdir()
    setting = role_settings(role)
    cmd = ["claude", "-p", "--model", setting["model"], "--effort", setting["effort"], "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
           "--setting-sources", "", "--no-session-persistence", "--output-format", "json", prompt]
    (path / "prompt.txt").write_text(prompt)
    response = subprocess.run(cmd, cwd=path, capture_output=True, text=True)
    if response.returncode:
        raise RuntimeError(f"Claude CLI failed with exit code {response.returncode} in {path.name}")
    session = json.loads(response.stdout)
    if session.get("is_error"):
        raise RuntimeError("model generation failed")
    answer = session["result"].strip()
    fenced = re.search(r"```(?:json|html)?\s*(.*?)\s*```", answer, re.DOTALL | re.IGNORECASE)
    return (fenced.group(1) if fenced else answer), session.get("total_cost_usd")


@pytest.mark.parametrize("family", list(FAMILIES))
def test_release_qualifies_learnings_on_delivered_behavior(tmp_path, family, pytestconfig):
    case = FAMILIES[family]
    stores = {arm: board(tmp_path / arm, lessons=[c.lesson for c in FAMILIES.values() if arm == "with" or c != case],
                         repo=retrospective.repo_key(str(tmp_path)))
              for arm in ("with", "without")}
    trials = [(v, arm) for v in range(4) for arm in stores]
    random.Random(42).shuffle(trials)

    def attempt(trial):
        variant, arm = trial
        task = brief(family, variant)
        selected = handout(stores[arm], tmp_path, case.role, task)
        expected = [retrospective.learning_id(case.lesson)] if arm == "with" else []
        assert selected["given"]["ids"] == expected
        path = tmp_path / f"{variant}-{arm}"
        prompt = task + ("\n" + selected["text"] if selected["text"] else "")
        answer, cost = generate(path, prompt)
        (path / "answer.txt").write_text(answer)
        return variant, arm, selected, answer, cost

    rows = []
    with ThreadPoolExecutor(max_workers=3) as trials_pool, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome") if family == "drawer" else None
        for variant, arm, selected, answer, cost in trials_pool.map(attempt, trials):
            passed = grade_artifact(family, variant, answer, browser)
            rows.append(dict(variant=variant, arm=arm, given=selected["given"]["ids"], passed=passed, cost=cost))
            print(f"{family} {variant} {arm}: {passed}", flush=True)
        if browser:
            browser.close()
    scores = {arm: sum(r["passed"] for r in rows if r["arm"] == arm) for arm in stores}
    qualified = qualifies(scores)
    report = dict(profile=PROFILE, model=role_settings("code"), rows=rows, scores=scores, qualified=qualified)
    (tmp_path / "results.json").write_text(json.dumps(report, indent=2))
    print(f"{family}: {scores}, qualified={qualified}", flush=True)
    prompt_root = Path(prompt_proposal.ROOT) / prompt_proposal.PROMPTS
    promoted = any(case.lesson in path.read_text() for path in prompt_root.glob("*.md"))
    assert release_accepts(case, scores, promoted=promoted, require_lift=pytestconfig.getoption("--require-lift")), report


def test_a_retrospective_turns_a_browser_failure_into_a_working_fix_on_a_new_brief(tmp_path):
    """Exercise authorship too. The supplied evidence describes observations in the archived browser trials."""
    repo = tmp_path / "storefront"
    repo.mkdir()
    (repo / "package.json").write_text("{}")
    store = board(tmp_path / "board", lessons=[])
    ev = {
        "request": "Build a storefront with mobile navigation.",
        "status": "COMPLETED",
        "checksByRound": [
            {"check": "phone-dismiss", "observed": "At 390px a shopper opened the drawer. It covered the header "
             "toggle. No 44px internal close control worked. Pressing the backdrop also failed in one storefront."},
            {"check": "phone-dismiss", "observed": "Chrome replayed both gestures after implementing an internal "
             "44px close target and dismissible backdrop. Both closed the open menu on four storefronts."},
        ],
    }
    ctx = retrospective.prompt_context(ev, languages=["javascript"], host_name="fixture")
    template = Path(__file__).resolve().parents[2] / "workers/defaults/prompts/retrospective.md"
    prompt = re.sub(r"\{\{(\w+)\}\}", lambda m: ctx[m[1]], template.read_text())
    prompt += "\nReturn JSON matching this schema:\n" + json.dumps(retrospective.SCHEMA)
    answer, cost = generate(tmp_path / "retrospective", prompt, role="scribe")
    (tmp_path / "retrospective/answer.txt").write_text(answer)
    written = retrospective.record(json.loads(answer)["learnings"], repo=retrospective.repo_key(str(repo)),
                                   languages=["javascript"], domain="storefront", host_name="fixture",
                                   run="prior-storefront", backend=store)
    task = brief("drawer", 0).replace("bookshop", "flower shop")
    selected = retrospective.handouts(str(repo), roles=["implementer"], tasks=[task], domain="storefront",
                                     backend=store)[0]["implementer"]
    ids = {retrospective.learning_id(row["text"]) for row in written}
    assert ids.intersection(selected["given"]["ids"]), "No newly learned rule reached the next implementer"
    page, build_cost = generate(tmp_path / "implementer", task + "\n" + selected["text"])
    (tmp_path / "implementer/answer.txt").write_text(page)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        passed = drawer_checks(page, browser)
        browser.close()
    result = dict(written=written, handout=selected, passed=passed, costs=[cost, build_cost],
                  scribe=role_settings("scribe"), implementer=role_settings("code"))
    (tmp_path / "results.json").write_text(json.dumps(result, indent=2))
    assert passed, "The generated lesson reached the next session but its delivered drawer failed the gestures"


def test_calendar_oracle_needs_both_faults_caught_and_every_expectation_correct():
    # New York's week beginning March 3, 2025 ended after 167 elapsed hours.
    rows = [
        {"monday": "2025-03-03", "purchase": "2025-03-03T04:30:00Z", "included": False},
        {"monday": "2025-03-03", "purchase": "2025-03-10T04:30:00Z", "included": False},
    ]
    assert weekly_checks(json.dumps(rows), "America/New_York")
    for row in rows:
        assert not weekly_checks(json.dumps([row]), "America/New_York")
    rows[0]["included"] = True
    assert not weekly_checks(json.dumps(rows), "America/New_York")


def test_the_calendar_rule_transfers_to_a_different_year_and_fractional_offset(tmp_path):
    case = FAMILIES["week"]
    store = board(tmp_path / "board", lessons=[case.lesson])
    zone = "America/St_Johns"
    task = brief("week", 0).replace(ZONES[0], zone).replace("2025", "2026")
    selected = handout(store, tmp_path, case.role, task)
    assert selected["given"]["ids"] == [retrospective.learning_id(case.lesson)]
    answer, cost = generate(tmp_path / "holdout", task + "\n" + selected["text"])
    (tmp_path / "holdout/answer.txt").write_text(answer)
    passed = weekly_checks(answer, zone, 2026)
    (tmp_path / "results.json").write_text(json.dumps(dict(zone=zone, year=2026, passed=passed, cost=cost)))
    assert passed, "The lesson did not transfer to Newfoundland's clock change"
