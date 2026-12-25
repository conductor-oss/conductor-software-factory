"""The starting pack: what an agent would otherwise go and read, in its prompt. In three runs 73% of agents'
commands were reading (`sed -n`, `rg`, `nl`, `board show`, `find`, `pwd`, `git log`), about 35 seconds each."""
from __future__ import annotations

import json
import re
import os
from pathlib import Path

from common import context_pack, git


def _repo(tmp_path):
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, "design"))
    os.makedirs(os.path.join(work, ".cc"))
    os.makedirs(os.path.join(work, "src"))
    open(os.path.join(work, "design", "architecture.md"), "w").write("# Architecture\n\nThe server is `src/server.py`.\n")
    open(os.path.join(work, ".cc", "design.md"), "w").write("Applies: design/architecture.md\n")
    open(os.path.join(work, ".cc", "checks.json"), "w").write(json.dumps([{"id": "smoke", "command": "sh .cc/checks/smoke.sh"}]))
    open(os.path.join(work, "package.json"), "w").write(json.dumps({"scripts": {"test": "node --test", "start": "node server.js"}}))
    open(os.path.join(work, "Makefile"), "w").write("build:\n\techo\ntest: build\n\techo\n")
    open(os.path.join(work, "src", "server.py"), "w").write("import os\n\nclass Server:\n    def start(self):\n        return 1\n")
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "fix the lost update")
    return work


def test_the_pack_says_where_the_agent_is_what_changed_and_how_the_project_is_built(tmp_path):
    work = _repo(tmp_path)
    pack = context_pack.build(work)
    assert f"Working directory: `{os.path.realpath(work)}`" in pack and "Branch `" in pack       # no `pwd`, no `git status`
    assert "fix the lost update" in pack and "A src/server.py" in pack                          # the change log
    assert "src/server.py" in pack or "src/" in pack                                           # the map
    assert "`package.json` scripts: test: node --test; start: node server.js" in pack
    assert "`Makefile` targets: build, test" in pack
    assert "## `design/architecture.md`" in pack and "The server is `src/server.py`" in pack     # the documents
    assert "- smoke [?]: `sh .cc/checks/smoke.sh`" in pack                                     # each check: id, level, command
    assert "Do not read it again" in pack


def test_an_items_files_come_line_numbered_and_a_large_one_as_its_outline(tmp_path):
    work = _repo(tmp_path)
    open(os.path.join(work, "src", "big.py"), "w").write("\n".join(["def f%d():\n    return %d\n" % (n, n) for n in range(3000)]))
    pack = context_pack.build(work, item={"id": "fix", "files": ["src/server.py", "src/big.py", "../outside.py", "missing.py"]})
    assert "## `src/server.py` (line-numbered, as it is now)" in pack and "    3  class Server:" in pack
    assert "## `src/big.py`:" in pack and "too large to include" in pack and "def f0():" in pack
    assert "outside.py" not in pack and "missing.py" not in pack


def test_a_reviewer_gets_the_diff_of_what_its_agent_changed(tmp_path):
    work = _repo(tmp_path)
    open(os.path.join(work, "src", "server.py"), "a").write("    def stop(self):\n        return 0\n")
    pack = context_pack.build(work, item={"id": "fix", "files": ["src/server.py"]}, review=True)
    assert "## The diff of this item's files" in pack and "+    def stop(self):" in pack


def test_a_qa_charter_gets_the_files_of_its_risks_and_the_board(tmp_path):
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, ".cc", "qa"))
    open(os.path.join(work, ".cc", "qa", "risk-map.json"), "w").write(json.dumps(
        {"risks": [{"id": "lost-update", "risk": "high", "files": ["src/server.py"], "hypothesis": "two writers"}]}))
    os.makedirs(os.path.join(work, ".cc-cache", "board"))
    open(os.path.join(work, ".cc-cache", "board", "board.json"), "w").write(json.dumps(
        {"items": [{"id": "lost-update", "state": "in_progress", "title": "Hunt the lost update"}],
         "lessons": [{"by": "agent:x", "text": "start it with PORT=0"}], "directives": []}))
    pack = context_pack.build(work, item={"id": "lost-update", "risks": ["lost-update"]})
    assert "## `src/server.py` (line-numbered" in pack
    assert "- lost-update [high, None]" in pack and "two writers" in pack                     # the risk map, compact
    assert "lost-update [in_progress] Hunt the lost update" in pack and "start it with PORT=0" in pack


def test_the_rounds_part_is_built_once_and_again_only_when_the_tree_changes(tmp_path):
    work = _repo(tmp_path)
    first = context_pack.round_part(work)
    cached = os.listdir(os.path.join(work, context_pack.CACHE_REL))
    assert len(cached) == 1 and context_pack.round_part(work) == first
    open(os.path.join(work, "src", "new.py"), "w").write("x = 1\n")                             # a change in the tree
    assert "new.py" in context_pack.round_part(work) and len(os.listdir(os.path.join(work, context_pack.CACHE_REL))) == 2


def test_the_pack_stays_within_its_budget_and_says_where_the_rest_is(tmp_path):
    work = _repo(tmp_path)
    open(os.path.join(work, "design", "architecture.md"), "w").write("# Big\n" + ("word " * 20000) + "\n## Tail\n")
    part = context_pack.round_part(work)
    assert len(part) <= context_pack.ROUND_BUDGET + 200
    assert "read `design/architecture.md` for the rest" in part


def test_every_agent_prompt_carries_the_pack_and_the_task_fills_it(tmp_path):
    prompts = os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts")
    for name in ("swarm_work", "swarm_review_item", "qa_work", "qa_challenge", "swarm_plan", "qa_plan",
                 "swarm_evaluate", "qa_evaluate"):
        assert open(os.path.join(prompts, f"{name}.md")).read().count("{{context}}") == 1, name
    from coding_agent import tasks
    work = _repo(tmp_path)
    assert "fix the lost update" in tasks._starting_pack(work, {"item": json.dumps({"id": "a", "files": ["src/server.py"]})}, "swarm_work")
    assert tasks._starting_pack("/nonexistent", {}, "swarm_work") == ""                         # never a reason to fail
    t = tasks.timing([[4.0, "sed -n '1,200p' README.md"], [9.5, "rg Server src"], [20.0, "edit src/server.py"], [31.0, "npm test"]])
    assert t == {"commands": 4, "reading": 2, "firstCommandSeconds": 4.0, "firstEditSeconds": 20.0}


def test_a_build_on_a_product_teams_hand_off_gets_its_brief_bar_and_roadmap_in_every_prompt(tmp_path):
    """A product run's hand-off (docs/PRODUCT.md) reached a build only as file names in its request."""
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, "product"))
    for name, text in (("brief.md", "# Brief\n\nFor 5-30 person service teams."), ("bar.md", "# The bar\n\n## J1 Log a call\n\n**Threshold:** under 60 s"),
                       ("roadmap.md", "# Roadmap\n\n## 1. Build the Today queue")):
        open(os.path.join(work, "product", name), "w").write(text + "\n")
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "the product hand-off")
    pack = context_pack.build(work)
    assert "## `product/bar.md`" in pack and "under 60 s" in pack
    assert "## `product/brief.md`" in pack and "## `product/roadmap.md`" in pack and "Build the Today queue" in pack


def test_the_starting_pack_reaches_the_agent_through_the_real_rendering(tmp_path):
    """Until 2026-11-21 the renderer blanked every unfilled placeholder of a bundled prompt, `{{context}}` with them:
    no agent ever got its starting pack, while the tests above (the template has the slot; the pack builds) passed."""
    from common import templating
    from coding_agent import tasks
    work = _repo(tmp_path)
    prompts = os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts")
    keys = sorted(n[:-3] for n in os.listdir(prompts) if n.endswith(".md") and "{{context}}" in open(os.path.join(prompts, n)).read())
    assert {"swarm_work", "swarm_design", "swarm_kickoff", "swarm_plan", "qa_work", "product_work"} <= set(keys)
    for key in keys:
        context = {"request": "r"}
        if key == "swarm_verify":
            context["verificationContext"] = "Application entry point: ./start.sh"
        rendered = templating.resolve_prompt_details("", template=None, template_key=key, context=context,
                                                     worktree=work).prompt
        assert "{{context}}" in rendered, key
        filled = context_pack.fill_prompt(rendered, tasks._starting_pack(work, context, key), context)
        if key == "swarm_verify":
            assert filled.count(context["verificationContext"]) == 1 and "fix the lost update" not in filled, key
        else:
            assert "Everything below is already read for you" in filled and "fix the lost update" in filled, key


def test_check_authors_receive_source_for_their_own_scenario(tmp_path):
    from coding_agent.tasks import _starting_pack
    work = _repo(tmp_path)
    for module in ("inventory", "terrain"):
        os.makedirs(os.path.join(work, "src", module))
        with open(os.path.join(work, "src", module, "__init__.py"), "w") as source:
            source.write(f"class {module.title()}: pass\n")
    git.git(work, "add", "src")
    for module, other in (("inventory", "terrain"), ("terrain", "inventory")):
        pack = _starting_pack(work, {"request": "change inventory and terrain", "check": json.dumps({"scenario": module})},
                              "swarm_author_check")
        assert f"class {module.title()}:" in pack and f"class {other.title()}:" not in pack


def test_driver_evidence_is_bounded_to_unlabelled_repository_scripts_without_following_links(tmp_path):
    folder = tmp_path / '.cc' / 'checks'
    folder.mkdir(parents=True)
    (folder / 'browser.mjs').write_text('await page.goto(url)')
    (tmp_path / 'outside.py').write_text('import pytest')
    (folder / 'linked.py').symlink_to(tmp_path / 'outside.py')
    checks = [{"id": name, "command": "node .cc/checks/" + path} for name, path in (
        ('ui', 'browser.mjs'), ('linked', 'linked.py'), ('traversal', '../../outside.py'))]
    text = context_pack.check_driver_evidence(str(tmp_path), checks + [{**checks[0], 'id':'known', 'level':'smoke'}])
    assert '- ui: browser/device' in text and all(name not in text for name in ('known', 'linked', 'traversal'))


def _earlier(work, **fields):
    os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
    with open(os.path.join(work, context_pack.EARLIER_REL), "w") as fh:
        json.dump({"run": "aaaabbbb-1111", "kind": "swarm", "verdict": "DELIVERED", **fields}, fh)


def test_a_continuation_is_told_what_changed_since_the_earlier_run_and_where_it_stopped(tmp_path):
    """A follow-up's plan cost 2.2 times a fresh one, most of it reading what the earlier run had established."""
    work = _repo(tmp_path)
    base = git.git(work, "rev-parse", "HEAD").stdout.strip()
    open(os.path.join(work, "src", "server.py"), "a").write("\n# the earlier run's change\n")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "earlier run")
    ended = git.git(work, "rev-parse", "HEAD").stdout.strip()
    open(os.path.join(work, "README.md"), "w").write("# merged since\n")
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "a person merged a readme")
    _earlier(work, commit=ended, base=base, brief="WHERE THE EARLIER RUN STOPPED (run aaaabbbb): it was delivered.")
    pack = context_pack.build(work)
    since = pack.split("## Since the earlier run", 1)[1]
    assert "swarm aaaabbbb, DELIVERED" in pack and "a person merged a readme" in since
    assert "README.md" in since.split("What the earlier run itself changed")[0]
    assert "src/server.py" in since.split("What the earlier run itself changed")[1]
    assert "it was delivered" in since


def test_a_continuation_with_nothing_changed_since_is_told_so_and_shown_what_the_earlier_run_changed(tmp_path):
    work = _repo(tmp_path)
    base = git.git(work, "rev-parse", "HEAD").stdout.strip()
    open(os.path.join(work, "src", "server.py"), "a").write("\n# changed\n")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "earlier run")
    _earlier(work, commit=git.git(work, "rev-parse", "HEAD").stdout.strip(), base=base, kind="qa", verdict="")
    since = context_pack.build(work).split("## Since the earlier run", 1)[1]
    assert "Nothing has changed since it ended" in since and "src/server.py" in since


def test_a_new_run_has_no_since_section(tmp_path):
    assert "Since the earlier run" not in context_pack.build(_repo(tmp_path))


def _commit(work, message):
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", message)


def test_every_agent_is_handed_what_qa_and_the_product_review_found_and_whether_the_code_changed_since(tmp_path):
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, ".cc", "qa"))
    os.makedirs(os.path.join(work, "product"))
    json.dump({"verdict": "QA_FINDINGS", "counts": {"confirmed": 1, "passed": 9}, "assessment": "One crash.",
               "defects": [{"title": "The server dies on an unreadable file", "severity": "high",
                            "cause": "src/server.py:2", "tests": ["http/unreadable"]}],
               "findings": [{"id": "http/unreadable", "status": "confirmed", "runsText": "3 of 3 runs",
                             "command": "node .cc/qa/tests/http/unreadable.mjs", "expected": "keeps answering",
                             "observed": "ECONNRESET", "rootCause": {"file": "src/server.py", "line": 2, "why": "no handler"}},
                            {"id": "ok/one", "status": "passed", "command": "node ok.mjs"}]},
              open(os.path.join(work, ".cc", "qa", "report.json"), "w"))
    open(os.path.join(work, ".cc", "qa", "report.md"), "w").write("# QA report\n" + "long " * 5000)
    open(os.path.join(work, "product", "review.md"), "w").write("# Product review\n\n**Verdict:** ready-with-fixes\n")
    _commit(work, "qa and review")
    found = context_pack.build(work).split("## What QA and the product review found", 1)[1]
    assert "no code has changed since" in found
    assert "[high] The server dies on an unreadable file (cause src/server.py:2)" in found
    assert "`node .cc/qa/tests/http/unreadable.mjs`" in found and "got: ECONNRESET" in found and "ok/one" not in found
    assert "**Verdict:** ready-with-fixes" in found
    assert "## `.cc/qa/report.md`" not in context_pack.build(work)      # its digest replaces the cut-down markdown
    open(os.path.join(work, "src", "server.py"), "a").write("\n# a fix\n")
    _commit(work, "a fix")
    assert "1 file(s) of the code changed since" in context_pack.build(work) and "src/server.py" in context_pack.build(work)


def test_a_large_qa_report_keeps_every_defect_and_test_command_and_cuts_only_the_details(tmp_path):
    """Fix run 6abd2148: the digest, cut to half its budget, held 5 of 33 defects; the lead read report.json 4 times."""
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, ".cc", "qa"))
    tests = [f"t/{n}" for n in range(80)]
    json.dump({"verdict": "QA_FINDINGS", "defects": [{"title": f"defect {n}", "severity": "high", "cause": f"src/a.py:{n}",
                                                      "tests": tests[2 * n:2 * n + 2]} for n in range(40)],
               "findings": [{"id": t, "status": "confirmed", "command": f"run {t}", "expected": "x" * 200,
                             "observed": "y" * 260} for t in tests]},
              open(os.path.join(work, ".cc", "qa", "report.json"), "w"))
    text = context_pack._qa_digest(work, budget=12_000)
    assert all(f"[high] defect {n} (cause src/a.py:{n})" in text for n in range(40))
    assert all(f"`{t}`: `run {t}`" in text for t in tests)
    assert "test(s) without details here" in text and "got: " + "y" * 260 in text


def test_the_files_a_person_names_are_in_every_agents_pack_and_binary_ones_by_path(tmp_path):
    from swarm import tasks as st
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, "notes", "shots"))
    open(os.path.join(work, "notes", "decisions.md"), "w").write("We chose Postgres.\n")
    open(os.path.join(work, "notes", "shots", "a.png"), "wb").write(b"\x89PNG\0\0")
    assert st.context_files("notes\n src/server.py, missing.md") == ["notes", "src/server.py", "missing.md"]
    assert st.context_files(["notes"]) == ["notes"] and st.context_files('["notes"]') == ["notes"]
    os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
    json.dump(st.context_files("notes\nsrc/server.py\nmissing.md"),
              open(os.path.join(work, context_pack.CONTEXT_FILES_REL), "w"))
    given = context_pack.build(work).split("## Files the person handed you", 1)[1]
    assert "We chose Postgres." in given and "### `src/server.py`" in given
    assert "- `notes/shots/a.png`" in given and "Named but not found: `missing.md`" in given


def test_a_first_look_lens_is_not_told_what_the_product_was_meant_to_be(tmp_path):
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, "product"))
    open(os.path.join(work, "product", "brief.md"), "w").write("# Brief\nA habit tracker for runners.\n")
    open(os.path.join(work, "product", "review.md"), "w").write("# Product review\nverdict\n")
    _commit(work, "the hand-over")
    seen = context_pack.build(work, item={"id": "first-look", "lens": "narrative"})
    assert "habit tracker for runners" not in seen and "Product review" not in seen and "## The repository" in seen
    assert "habit tracker for runners" in context_pack.build(work, item={"id": "screens", "lens": "ui-review"})


def test_a_lead_is_handed_the_files_the_review_and_qa_cite_the_reviews_first(tmp_path):
    work = _repo(tmp_path)
    os.makedirs(os.path.join(work, ".cc", "qa"), exist_ok=True)
    os.makedirs(os.path.join(work, "web"))
    os.makedirs(os.path.join(work, "product"))
    open(os.path.join(work, "web", "app.mjs"), "w").write("export function boot() {\n  return 1;\n}\n")
    open(os.path.join(work, "product", "review.md"), "w").write("Evidence: web/app.mjs:2 and app.mjs:1\n")
    json.dump({"defects": [{"title": "t", "severity": "high", "cause": "src/server.py:2", "tests": []}], "findings": []},
              open(os.path.join(work, ".cc", "qa", "report.json"), "w"))
    _commit(work, "results")
    assert context_pack.cited_files(work) == ["web/app.mjs", "src/server.py"]
    lead = context_pack.build(work)
    assert "### `web/app.mjs` (line-numbered" in lead and "export function boot" in lead
    assert "The files QA and the product review cite" not in context_pack.build(work, item={"id": "x", "files": []})


def test_a_lead_gets_source_from_the_request_and_an_item_gets_only_its_own_predictions(tmp_path):
    from coding_agent.tasks import _starting_pack
    work = _repo(tmp_path)
    src = tmp_path / "w" / "src"
    (src / "Shell.tsx").write_text("const activeNavigation = true;\n")
    (src / "money.ts").write_text("const centsPerDollar = 100;\n")
    git.git(work, "add", "src")
    context = {"request": "Check the UX and styling consistency"}
    lead = _starting_pack(work, context, "swarm_plan")
    assert "activeNavigation" in lead and "centsPerDollar" not in lead
    context["item"] = json.dumps({"id": "fix", "title": "Correct money rounding"})
    item = _starting_pack(work, context, "swarm_work")
    assert "centsPerDollar" in item and "activeNavigation" not in item
    assert "const centsPerDollar" not in context_pack.build(work, item={"lens": "narrative", "title": "money"}, request="money")
    (src / "money.ts").write_text("const newerMoney = true;\n")
    pack = context_pack.build(work, item={"title": "money", "files": ["src/money.ts"]}, request="")
    assert pack.count("const newerMoney") == 1 and "centsPerDollar" not in pack


def test_a_prompt_omits_only_a_check_inventory_it_already_contains(tmp_path):
    pack = context_pack.build(_repo(tmp_path))
    command = "sh .cc/checks/smoke.sh"
    rich = f"   - `smoke` [integration]: `{command}` (covers: app starts)"
    context = {"existingChecks": rich}
    template = rich + "\n{{context}}"
    compact = f"- smoke [?]: `{command}`"
    filled = context_pack.fill_prompt(template, pack, context)
    assert filled.count(command) == 1 and rich in filled and "src/server.py" in filled
    assert context_pack.fill_prompt("{{context}}", pack, context) == pack
    updated = pack.replace(compact, compact + "\n- fresh: `run new`")
    assert context_pack.fill_prompt(template, updated, context) == template.replace("{{context}}", updated)
    changed = pack.replace(command, "sh new-smoke.sh")
    assert context_pack.fill_prompt(template, changed, context) == template.replace("{{context}}", changed)


def test_inferred_files_are_bounded_tracked_current_regular_files(tmp_path):
    work = _repo(tmp_path)
    src = tmp_path / "w" / "src"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "money.ts").write_text("must not escape")
    (src / "moneyLink.ts").symlink_to(outside / "money.ts")
    (src / "moneyBinary.ts").write_bytes(b"binary must not appear\0")
    (src / "moneySecrets.ts").write_text("must not expose")
    (src / "swapped").mkdir()
    (src / "swapped" / "money.ts").touch()
    for index in range(7):
        (src / f"money{index}.ts").write_text("export const money = 'sample';\n" * 200)
    git.git(work, "add", "src")
    (src / "swapped" / "money.ts").unlink()
    (src / "swapped").rmdir()
    (src / "swapped").symlink_to(outside, target_is_directory=True)
    (src / "money.ts").write_text("untracked must not appear")
    request = "money money0 money1 money2 money3 money4 money5 money6 moneyLink moneyBinary moneySecrets"
    answer = context_pack.source_prefill(work, request, "")
    assert answer == context_pack.source_prefill(work, request, "") and 500 < len(answer) <= context_pack.PREFILL_BUDGET
    assert "opening excerpt" in answer and "must not" not in answer
    assert not context_pack.source_prefill(work, "swapped/money.ts moneyBinary moneyLink moneySecrets", "")
    assert not context_pack.source_prefill(work, "unrelated database migration", "")


def test_a_cross_screen_styling_review_gets_evidence_with_paths_and_line_numbers(tmp_path):
    work = _repo(tmp_path)
    screens = tmp_path / "w" / "src" / "screens"
    screens.mkdir()
    (screens / "Account.tsx").write_text('function Account() {\nreturn <h1 className="heading">My account</h1>;\n}')
    (screens / "Account.test.tsx").write_text('<h1>not a real screen</h1>')
    git.git(work, "add", "src")
    sample = context_pack.source_prefill(work, "check UX and styling consistencies", "")
    assert '`src/screens/Account.tsx`\n2: return <h1' in sample and 'not a real screen' not in sample
    assert 'Screen samples' not in context_pack.source_prefill(work, "update account title", "")


def test_changes_only_qa_planner_receives_the_range_prior_coverage_and_source_landmarks(tmp_path):
    from pathlib import Path
    from coding_agent.tasks import _starting_pack

    work = Path(_repo(tmp_path))
    base = git.head(str(work))
    (work / "README.md").write_text("Use the new HTTP port.\n")
    (work / "src/server.py").unlink()
    (work / "src/app.rs").write_text("pub fn listen() {}\n")
    (work / "src/link.py").symlink_to(tmp_path / "outside.py")
    (tmp_path / "outside.py").write_text("def must_stay_outside(): pass")
    git.git(str(work), "add", "-A")
    git.git(str(work), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "change interface")
    scope = {"mode": "changes", "base": base, "end": git.head(str(work)),
             "files": ["README.md", "src/server.py", "src/app.rs", "src/link.py"]}
    (work / ".cc-cache").mkdir(exist_ok=True)
    manifest = work / ".cc-cache/qa-scope.json"
    manifest.write_text(json.dumps(scope))
    (work / ".cc/qa").mkdir()
    (work / ".cc/qa/suites.json").write_text(json.dumps([{"id": "existing-smoke", "suite": "functional"}]))
    (work / ".cc/build.json").write_text(json.dumps({"command": "cargo build", "env": {"key": "private-value"}}))
    text = _starting_pack(str(work), {}, "qa_plan")
    assert all(x in text for x in ("src/server.py +0/-", "pub fn listen", "Use the new HTTP port.", "existing-smoke", "cargo build"))
    assert "must_stay_outside" not in text and "private-value" not in text
    (work / ".cc/app.json").write_text('{"type":"cli"}')
    assert not text.startswith(context_pack.QA_PACKET_PREFIX)
    (work / ".cc/build.json").write_text(json.dumps({"command": "cargo build", "env": {"CARGO_TARGET_DIR": ".cc-cache/build"}}))
    packet = _starting_pack(str(work), {}, "qa_plan")
    assert packet.startswith(context_pack.QA_PACKET_PREFIX)
    assert "env CARGO_TARGET_DIR=.cc-cache/build cargo build" in packet
    (work / ".cc/app.json").write_text('{"type":"web"}')
    assert not _starting_pack(str(work), {}, "qa_plan").startswith(context_pack.QA_PACKET_PREFIX)
    manifest.write_text('{"mode":"full"}')
    assert "## The repository" in _starting_pack(str(work), {}, "qa_plan")


def test_qa_planner_uses_the_changeset_brief_only_with_a_manifest_and_preserves_custom_prompts(tmp_path):
    from common.templating import resolve_prompt_details

    work = _repo(tmp_path)
    manifest = Path(work, ".cc-cache/qa-scope.json")
    manifest.parent.mkdir(exist_ok=True)

    def prompt(override=None):
        return resolve_prompt_details("", template=override, template_key="qa_plan",
                                      context={"request": "test the upgrade"}, worktree=work).prompt

    for contents in ('{"mode":"full"}', 'invalid', '{}'):
        manifest.write_text(contents)
        assert "PLAN IN MINUTES" in prompt() and "first response" not in prompt()
    manifest.write_text('{"mode":"changes","files":["src/server.py"]}')
    assert "first response" in prompt() and "PLAN IN MINUTES" not in prompt()
    assert "test the upgrade" in prompt() and "{{context}}" in prompt()
    assert prompt("My plan for {{request}}") == "My plan for test the upgrade"


def _templated(tmp_path):
    """A tree built from an app template: its manifest names the example's files in `layout`."""
    work = str(tmp_path / "t")
    git.ensure_ready(work)
    for path, text in {"src/api/client.ts": "export function listNotes() { return [] }\n",
                       "src/routes/NotesList.tsx": "export function NotesList() { return null }\n",
                       "src/routes/NoteDetail.tsx": "export function NoteDetail() { return null }\n",
                       "src/big.ts": "".join(f"export function f{n}() {{ return {n} }}\n" for n in range(2000)),
                       "notes.md": "not in the layout\n",
                       ".app-template/template.json": json.dumps({"id": "t", "layout": {
                           "src/api/client.ts": "the typed client", "src/routes": "the pages",
                           "src/big.ts": "a large file", "src/missing.ts": "not in the tree"}})}.items():
        os.makedirs(os.path.dirname(os.path.join(work, path)) or work, exist_ok=True)
        open(os.path.join(work, path), "w").write(text)
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "scaffold")
    return work


def test_an_items_agent_gets_the_templates_files_and_a_lead_in_a_session_reads_for_itself(tmp_path):
    """The todo lead of run d268593a read 19 template files one by one; given them all in a session (dafabddf) it read
    none but split the app into six items by layer. An item's agent gets them; a lead gets them only in a completion."""
    work = _templated(tmp_path)
    item = {"id": "ui", "brief": "Replace src/routes/NotesList.tsx and src/api/client.ts with todos."}
    pack = context_pack.build(work, item=item, request="x")
    assert "### `src/api/client.ts`: the typed client\n```\nexport function listNotes()" in pack
    assert "### `src/routes/NoteDetail.tsx`: the pages" in pack and pack.count("### `src/routes/NotesList.tsx`") == 1
    assert "### `src/big.ts`: a large file. 2000 lines; its definitions, by line:" in pack
    assert "notes.md" not in pack.split("## The app template's files")[1] and "src/missing.ts" not in pack
    assert "## The app template's files" not in context_pack.build(work, request="A todo list app")
    assert context_pack.template_part(str(tmp_path / "w")) == ""   # a tree with no template


def test_a_lead_that_plans_in_one_answer_gets_the_whole_project_and_one_too_large_gets_none(tmp_path):
    work = _templated(tmp_path)
    project = context_pack.project_part(work)
    files = re.findall(r"^### `([^`]+)`", project, re.M)
    assert files[:4] == ["src/api/client.ts", "src/routes/NoteDetail.tsx", "src/routes/NotesList.tsx", "src/big.ts"]
    assert "notes.md" in files and not any(f.startswith(".app-template/") for f in files)
    pack = context_pack.build(work, request="A todo list app", project=project)
    assert "## The project's files, as they are now" in pack and "## The app template's files" not in pack
    for n in range(12):   # past the budget: the lead reads in a session
        open(os.path.join(work, f"src/m{n}.ts"), "w").write("x" * 9_000)
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "more")
    assert context_pack.project_part(work) is None
    empty = str(tmp_path / "e")
    git.ensure_ready(empty)
    assert context_pack.project_part(empty) == ""   # nothing to read: a new project fits


def test_an_item_gets_every_file_its_brief_names_by_path(tmp_path):
    work = _repo(tmp_path)
    item = {"id": "srv", "brief": "Change src/server.py and the Makefile; leave src/absent.py alone."}
    pack = context_pack.build(work, item=item, request="x")
    assert "## `src/server.py` (line-numbered, as it is now)" in pack and "src/absent.py` (" not in pack


def test_a_leads_outline_covers_the_folders_the_person_named_and_never_another_projects(tmp_path):
    """Run e67c9685's game lives in a repository beside an operating system: an outline of the whole repository was
    40 KB of the other project. Named, the game's 43 files outline in 38 KB; unnamed and too large, there is none."""
    work = str(tmp_path / "mono")
    git.ensure_ready(work)
    for path, text in {"game/src/main.ts": "export function start() {}\n", "game/README.md": "# game\n",
                       **{f"os/kernel{k}.ts": "".join(f"export function syscall{n}(): number {{ return {n} }}\n" for n in range(60))
                          for k in range(40)}}.items():
        os.makedirs(os.path.dirname(os.path.join(work, path)), exist_ok=True)
        open(os.path.join(work, path), "w").write(text)
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "two projects")
    assert context_pack.outline_part(work) == ""   # the whole repository does not fit, and nothing is named
    assert "Every source file's definitions" not in context_pack.build(work, request="x")   # only a lead asks
    os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
    json.dump(["game"], open(os.path.join(work, context_pack.CONTEXT_FILES_REL), "w"))
    named = context_pack.outline_part(work)
    assert "### `game/src/main.ts`: 1 lines" in named and "kernel" not in named and "README" not in named
    assert named in context_pack.build(work, request="x", lead=True)


def test_a_build_item_gets_only_the_component_design_it_cites_once(tmp_path):
    from common import context_pack
    design = tmp_path / "design"
    (design / "components").mkdir(parents=True)
    (design / "components/api.md").write_text("# API")
    (design / "components/db.md").write_text("# DB")
    (design / "architecture.md").write_text("# System")
    item = {"id": "api", "brief": "Read `design/components/api.md` and `design/architecture.md`."}
    assert context_pack._cited_designs(str(tmp_path), item) == ["design/components/api.md"]
    assert "## `design/components/api.md` (the design this item builds to)" in context_pack.item_part(str(tmp_path), item)
