"""Every swarm run's retrospective: what it reads, that it runs once, how it is started, and that every agent of
the next run gets what it learned."""
import json
import os
import re

import common  # noqa: F401 -- sys.path shim
from conftest import learning_brief
from common import blackboard as bb, git, retrospective as retro, team_board as tb

WF = os.path.join(os.path.dirname(__file__), "..", "workflows")


def _relevant(**run):
    """Every learning on a run's lists, the lists in the order a run reads them."""
    return [f for items in retro.lists(**run).values() for f in items]


def _iso(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))


_MANGLED = ('Run ended INCOMPLETE at 2/6 items; resp blocked.</summary>\n<learnings>'
            '[{"scope":"repo","text":"The resp package must not contain a value.go or any exported Value type: '
            'resp.md R.2 forbids a unified RESP2 value type.","evidence":"review of r-value","confidence":"high"},'
            '{"scope":"process","text":"Slice the resp package as r-reader/r-writer/r-errors per architecture.md.",'
            '"evidence":"r-value contradicted the design"}]</learnings>')


def _seed_run(run):
    tb.post_item(run, "lead", {"id": "parser", "title": "Parser", "files": ["parser.py"]})
    tb.set_state(run, "lead", "parser", tb.DONE)
    bb.post_fact(run, "harness", "dispatch", {"item": "parser", "round": 1, "rung": 0, "rungReason": "no history"})
    bb.post_fact(run, "harness", "dispatch", {"item": "parser", "round": 1, "rung": 1, "rungReason": "climbed"})
    bb.post_fact(run, "harness", "swarm_report", {"item": "parser", "kind": "parser", "round": 1, "attempt": 1,
                                                  "rung": 0, "done": True, "accepted": False, "cause": "not_accepted",
                                                  "summary": "wrote it", "reviewNotes": "ignores escapes",
                                                  "blockers": []})
    bb.post_fact(run, "harness", "swarm_report", {"item": "parser", "kind": "parser", "round": 1, "attempt": 2,
                                                  "rung": 1, "done": True, "accepted": True, "cause": "",
                                                  "summary": "handles escapes", "reviewNotes": "ok", "blockers": []})
    bb.post_fact(run, "harness", "swarm_wait", {"round": 1, "item": "cli", "on": ["parser"]})
    bb.post_fact(run, "harness", "swarm_smoke", {"round": 1, "item": "cli", "ok": False, "output": "boot failed"})
    bb.post_fact(run, "architect", "decision", {"question": "who owns parse()?", "decision": "the parser item"})
    tb.post_directive(run, "human:ops@example.com", "run", "standard library only", authority="human", sticky=True)


def _wf(run, status="COMPLETED"):
    return {"workflowId": run, "status": status, "input": {"repoPath": "/r"},
            "output": {"verdict": "DELIVERED", "spendUsd": 3.2, "rounds": 1},
            "tasks": [{"referenceTaskName": "measure__1", "status": "COMPLETED", "outputData": {"results": [
                {"id": "parse", "exitCode": 1, "output": "FAIL escapes"}, {"id": "cli", "exitCode": 0, "output": "OK"}]}}]}


def test_the_evidence_is_what_the_swarm_run_did(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    _seed_run("run-ev")
    ev = retro.evidence("run-ev", _wf("run-ev"), failures=[{"task": "x", "reason": "model not supported"}])
    item = next(x for x in ev["items"] if x["id"] == "parser")
    assert [a["cause"] for a in item["attempts"]] == ["not_accepted", ""] and item["attempts"][0]["review"] == "ignores escapes"
    assert [r["rung"] for r in item["rungs"]] == [0, 1] and item["state"] == tb.DONE
    assert ev["checksByRound"] == [{"step": "measure__1", "checks": 2,
                                    "failing": [{"id": "parse", "exit": 1, "stalled": None, "output": "FAIL escapes"}]}]
    assert ev["waits"] == [{"item": "cli", "on": ["parser"]}] and ev["smokeBreaks"][0]["output"] == "boot failed"
    assert ev["architectDecisions"][0]["decision"] == "the parser item"
    assert ev["humanSteering"][0]["text"] == "standard library only"
    assert ev["verdict"] == "DELIVERED" and ev["taskFailures"][0]["reason"] == "model not supported"
    assert retro.happened(ev) and not retro.happened(retro.evidence("run-empty", {"status": "FAILED"}))


def test_a_runs_retrospective_runs_once_whoever_starts_it(monkeypatch, tmp_path, fake_task_input):
    """The run's last step, its failure workflow, a console stop and the next run's catch-up may all start one:
    the first claim on the run's board wins and the others skip."""
    _iso(monkeypatch, tmp_path)
    from swarm import retro as sr
    _seed_run("run-once")
    monkeypatch.setattr(sr, "_workflow", lambda wid, tasks=False: _wf(wid))
    monkeypatch.setattr(sr, "task_failures", lambda wid: [])
    first = fake_task_input(runId="run-once", repoPath=str(tmp_path), verdict="DELIVERED")
    first.workflow_instance_id = "retro-A"
    out = sr.retro_evidence(first).output_data
    assert out["skip"] == "no" and out["runId"] == "run-once" and out["schema"] == retro.SCHEMA
    assert "ignores escapes" in out["promptContext"]["evidence"] and out["promptContext"]["verdict"] == "DELIVERED"
    second = fake_task_input(workflowId="run-once")  # as the failure workflow: only the failed run's id
    second.workflow_instance_id = "retro-B"
    assert sr.retro_evidence(second).output_data == {"skip": "yes", "reason": "already done", "runId": "run-once"}
    # The first one's own retry still proceeds.
    assert sr.retro_evidence(first).output_data["skip"] == "no"
    empty = fake_task_input(runId="run-nothing")
    empty.workflow_instance_id = "retro-C"
    monkeypatch.setattr(sr, "_workflow", lambda wid, tasks=False: {"status": "FAILED"})
    assert sr.retro_evidence(empty).output_data["reason"] == "nothing happened in the run"


def test_learnings_are_recorded_salvaged_scoped_and_never_a_reason_to_stop(monkeypatch, tmp_path, fake_task_input):
    """Run a062184f's agent put its learnings inside the summary string, the validator rejected them, and a
    placeholder was recorded; the rejected payload is untangled instead. A learning that records a limit without
    the way past it is never recorded (runs 806e18ba to 7601683b)."""
    _iso(monkeypatch, tmp_path)
    from swarm.retro import retro_record
    out = retro_record(fake_task_input(
        runId="run-rec", repoKey="/r", languages=["go"], host="h",
        retro={"structured": {"summary": "test", "learnings": [{"scope": "repo", "text": "a", "evidence": "b"}]},
               "structuredAttempts": [{"summary": _MANGLED}]})).output_data
    assert out["recorded"] == 2 and out["byScope"] == {"repo": 1, "process": 1}
    assert bb.read_facts("run-rec", kind=retro.RETRO_KIND)[-1]["data"]["summary"].startswith("Run ended INCOMPLETE")
    assert retro.defeatist("Chromium is not installed, treat browser checks as unrunnable")
    assert retro.defeatist("Playwright is unavailable in this sandbox")
    # Run 1d74e6bd's repository learning was dropped for the word alone; it describes commands, not a limit.
    assert not retro.defeatist("Missing manifest commands must produce a failed row; checks classify unavailable "
                               "commands by the `presence` marker, not merely by FAIL status.")
    assert not retro.defeatist("Chromium is not installed: install it under .cc-cache/ and use that")
    written = retro.record([{"scope": "environment", "text": "Chromium is not installed here, so it cannot run",
                             "evidence": "e"},
                            {"scope": "language", "language": "go", "text": "Go: run go vet before go test",
                             "evidence": "e"}], repo="/r", languages=["go"], host_name="h", run="r2")
    assert [w["scope"] for w in written] == ["language"]
    assert retro.record([{"scope": "language", "language": "go", "text": "Go: run go vet before go test",
                          "evidence": "e"}], repo="/r", languages=["go"], host_name="h", run="r3") == []


def test_every_agent_of_the_next_run_gets_the_learnings(monkeypatch, tmp_path, fake_task_input):
    _iso(monkeypatch, tmp_path)
    from swarm.tasks import swarm_item_prep
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    assert learning_brief(work, work, role="implementer") == ""  # nothing learned yet: no section at all
    retro.record([{"scope": "repo", "text": "parse() lives in parser.py; the CLI imports it", "evidence": "e"}],
                 repo=retro.repo_key(work), languages=[], host_name=retro.host(), run="r1")
    retro.record([{"scope": "repo", "text": "a reviewer of the CLI opens its own tests before its code", "evidence": "e",
                   "roles": ["reviewer"]}], repo=retro.repo_key(work), languages=[], host_name=retro.host(), run="r2")
    learned = learning_brief(work, work, role="implementer")
    assert learned.startswith("WHAT EARLIER RUNS LEARNED") and "parse() lives in parser.py" in learned
    item = {"id": "cli", "title": "CLI", "brief": "b", "kind": "cli", "rung": 0, "dependsOn": []}
    out = swarm_item_prep(fake_task_input(item=item, round=1, runId="r", workdir=work, repoPath=work)).output_data
    assert out["promptContext"]["learnings"] == learned and "own tests before its code" not in learned
    assert out["reviewContext"]["learnings"] == learning_brief(work, work, role="reviewer", task=json.dumps(item, indent=1))
    assert "own tests before its code" in out["reviewContext"]["learnings"]
    handed = retro.handouts(work, work, roles=("implementer", "reviewer"), tasks=[json.dumps(item, indent=1)])[0]
    assert out["learningsGiven"] == handed["implementer"]["given"] and out["learningsGiven"]["ids"]
    assert out["reviewLearningsGiven"] == handed["reviewer"]["given"]
    for name in ("swarm_work", "swarm_design", "swarm_review_item", "swarm_author_check", "swarm_author_adapter",
                 "swarm_verify"):
        text = open(os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts", f"{name}.md")).read()
        assert "{{learnings}}" in text, name
    item_tasks = json.load(open(os.path.join(WF, "swarm_item.json")))["tasks"]
    loop = next(t for t in item_tasks if t["taskReferenceName"] == "attempts")   # build and review run in its loop
    switch = next(t for t in loop["loopOver"] if t["taskReferenceName"] == "review_switch")
    review = next(t for t in switch["defaultCase"] if t["taskReferenceName"] == "review")
    assert review["inputParameters"]["promptContext"]["learnings"] == "${attempt.output.result.prep.reviewContext.learnings}"


def test_every_ending_starts_the_retrospective():
    swarm = json.load(open(os.path.join(WF, "swarm.json")))
    assert swarm["failureWorkflow"] == "run_retrospective"
    last = swarm["tasks"][-1]
    assert last["type"] == "START_WORKFLOW" and last["optional"] is True
    start = last["inputParameters"]["startWorkflow"]
    assert start["name"] == "run_retrospective" and "version" not in start
    assert start["input"]["runId"] == "${workflow.workflowId}" and start["input"]["workdir"] == "${setup.output.workdir}"
    memory = next(t for t in swarm["tasks"] if t["taskReferenceName"] == "memory_read")
    assert memory["inputParameters"]["runId"] == "${workflow.workflowId}"
    retro_wf = json.load(open(os.path.join(WF, "run_retrospective.json")))
    assert {"runId", "workflowId", "reason", "failureStatus"} <= set(retro_wf["inputParameters"])


def test_the_catch_up_starts_only_finished_runs_without_one(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    """A run stopped from the Conductor UI or CLI gets its retrospective when the next run starts."""
    _iso(monkeypatch, tmp_path)
    from swarm import retro as sr
    from datetime import datetime, timedelta, timezone
    iso = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"  # noqa: E731
    bb.post_fact("done-already", "retrospective", retro.RETRO_KIND, {"summary": "s"})
    # Conductor's search rows carry ISO times (an int parse of them gave up on every row, live).
    rows = [{"workflowId": "stopped", "status": "TERMINATED", "workflowType": "swarm", "startTime": iso(0)},
            {"workflowId": "done-already", "status": "COMPLETED", "workflowType": "swarm", "startTime": iso(0)},
            {"workflowId": "running", "status": "RUNNING", "workflowType": "swarm", "startTime": iso(0)},
            {"workflowId": "old", "status": "FAILED", "workflowType": "swarm", "startTime": iso(30)},
            {"workflowId": "me", "status": "COMPLETED", "workflowType": "swarm", "startTime": iso(0)}]
    assert retro.needing_retrospective(rows, retro.claimed) == ["stopped", "old", "me"]
    calls = []

    def api(method, path, body=None, **_):
        calls.append((method, path, body))
        if path.startswith("/workflow/search"):
            return {"results": rows}
        if method == "GET":
            return {"input": {"modelProfile": "openai-standard", "repoPath": "/r"}}
        return "retro-1"
    monkeypatch.setattr(sr.conductor_config, "api", api)
    assert sr.catch_up(current="me") == ["stopped"]
    assert sr._epoch_ms("2026-11-17T07:16:05.603Z") == 1794899765603 and sr._epoch_ms(5) == 5
    post = [c for c in calls if c[0] == "POST"]
    # On the run's own worker domain (none recorded here), through POST /workflow, which can carry one.
    assert post == [("POST", "/workflow", {"name": "run_retrospective",
                                           "input": {"runId": "stopped", "modelProfile": "openai-standard"}})]
    monkeypatch.setattr(sr.conductor_config, "api", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert sr.catch_up(current="me") == []  # never fails the run's first step


def test_a_run_that_failed_before_its_checkout_still_gets_a_retrospective(monkeypatch, tmp_path, fake_task_input):
    """Run ef98a646 failed at intake (a link gh could not fetch), so it had no checkout, and its retrospective's
    agent failed on an empty worktree. It reads the evidence from an empty repository of its own instead."""
    _iso(monkeypatch, tmp_path)
    import shutil
    from swarm import retro as sr
    monkeypatch.setattr(sr, "_workflow", lambda wid, tasks=False: {"status": "FAILED", "tasks": []})
    monkeypatch.setattr(sr, "task_failures", lambda wid: [{"task": "intake", "reason": "gh: Not Found (HTTP 404)"}])
    task = fake_task_input(workflowId="run-early-test", reason="swarm_intake: gh api exited 1", failureStatus="FAILED")
    task.workflow_instance_id = "retro-E"
    out = sr.retro_evidence(task).output_data
    try:
        assert out["skip"] == "no" and os.path.isdir(os.path.join(out["worktreePath"], ".git"))
        assert "gh: Not Found" in out["promptContext"]["evidence"]
    finally:
        shutil.rmtree(out.get("worktreePath") or "/nonexistent", ignore_errors=True)


def test_a_run_draws_on_each_of_its_lists(monkeypatch, tmp_path):
    """With a few places per scope and one 2.5 KB budget for all of them, the first store showed every agent 4 of
    its 63 process learnings and, on a repository with learnings of its own, none of the machine's. A run's lists
    are read whole, the repository's first, and each agent's share is taken from every one of them."""
    _iso(monkeypatch, tmp_path)
    for n in range(12):
        retro.record([{"scope": "process", "text": f"other project process rule number {n} for briefs", "evidence": "e"},
                      {"scope": "environment", "text": f"tool fact number {n} on this host", "evidence": "e"}][:2 if n < 5 else 1],
                     repo="/other", languages=[], host_name="h", run=f"o{n}")
    retro.record([{"scope": "repo", "text": "pin the exact stderr format in both the CLI and the tests briefs", "evidence": "e"},
                  {"scope": "language", "language": "go", "text": "run go vet before go test", "evidence": "e"}],
                 repo="/mine", languages=["go"], host_name="h", run="m1")
    rel = _relevant(repo="/mine", languages=["go"], host_name="h")
    assert [x["scope"] for x in rel] == ["repo", "language"] + ["environment"] * 5 + ["process"] * 12
    assert [x["text"] for x in rel if x["scope"] == "process"] == [
        f"other project process rule number {n} for briefs" for n in range(11, -1, -1)]
    assert _relevant(repo="/other", languages=[], host_name="h")[0]["scope"] == "environment"  # no list of its own
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: ["go"])
    six = learning_brief("/mine", role="implementer")
    # Every list gets its turn, the process list first, each newest first; six in all, whole learnings only.
    assert [re.sub(r"^- L[0-9a-f]{6} ", "- ", line) for line in six.splitlines()[1:]] == [
        "- [repo] pin the exact stderr format in both the CLI and the tests briefs",
        "- [language:go] run go vet before go test",
        "- [environment] tool fact number 4 on this host", "- [environment] tool fact number 3 on this host",
        "- [process] other project process rule number 11 for briefs",
        "- [process] other project process rule number 10 for briefs"]
    cap = len(six.splitlines()[0]) + 160
    short = learning_brief("/mine", role="implementer", cap=cap)
    assert "other project process rule number 11" in short and len(short) <= cap
    assert all(line.startswith("WHAT EARLIER") or re.match(r"- L[0-9a-f]{6} \[", line)
               for line in short.splitlines())  # whole learnings only


def test_each_role_gets_the_learnings_for_its_role_and_at_most_six(monkeypatch, tmp_path):
    """A learning that names roles reaches only those roles; one that names none (every learning recorded before
    roles were named) reaches every role. No agent is handed more than six, and the process list is never left
    out for a project's own."""
    _iso(monkeypatch, tmp_path)
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: ["go", "java", "javascript"])
    retro.record([{"scope": "repo", "text": "parse() lives in parser.py and the CLI imports it", "evidence": "e"},
                  {"scope": "repo", "text": "a verifier reproduces each finding before it reports it", "evidence": "e",
                   "roles": ["verifier"], "framework": "Spring Boot"},
                  {"scope": "repo", "text": "a reviewer reads the diff against architecture.md first", "evidence": "e",
                   "roles": ["Reviewer", "a-role-nobody-has"]}]
                 + [{"scope": "language", "language": lang, "text": f"{lang}: pin the toolchain version in the build",
                     "evidence": "e"} for lang in ("go", "java", "javascript")]
                 + [{"scope": "environment", "text": "go 1.26 is at /opt/homebrew/bin/go on this host", "evidence": "e"},
                    {"scope": "process", "text": "state the acceptance command in every brief", "evidence": "e"}],
                 repo="/mine", languages=["go"], host_name="h", run="r1")
    stored = {x["text"]: x for x in retro.everything()}
    assert stored["a reviewer reads the diff against architecture.md first"]["roles"] == ["reviewer"]
    assert stored["a verifier reproduces each finding before it reports it"]["framework"] == "spring-boot"
    assert "roles" not in stored["parse() lives in parser.py and the CLI imports it"]
    handed = {role: learning_brief("/mine", role=role, task="") for role in retro.ROLES}
    assert all(len(text.splitlines()) == 1 + retro.PER_ROLE for text in handed.values())
    assert all("state the acceptance command" in text for text in handed.values())
    assert "architecture.md first" in handed["reviewer"] and "reproduces each finding" not in handed["reviewer"]
    assert "reproduces each finding" in handed["verifier"] and "architecture.md first" not in handed["verifier"]
    assert not any("architecture.md first" in handed[r] or "reproduces each finding" in handed[r]
                   for r in ("lead", "evaluator", "check-author", "implementer"))
    assert "parse() lives in parser.py" in handed["implementer"]
    import pytest
    with pytest.raises(ValueError):
        learning_brief("/mine", role="tester")


def test_a_learning_without_roles_is_stored_byte_for_byte_as_before(monkeypatch, tmp_path):
    """The stored fact of a learning that names no roles and no framework has exactly the fields it had before
    they existed, so the files and the Postgres store keep the same bytes."""
    _iso(monkeypatch, tmp_path)
    retro.record([{"scope": "process", "text": "state the acceptance command in every brief", "evidence": "e",
                   "roles": [], "framework": ""}], repo="/mine", languages=[], host_name="h", run="r1")
    folder = os.path.join(tmp_path, "board", "facts", retro.LEARNINGS_RUN, "learning")
    fact = json.load(open(os.path.join(folder, os.listdir(folder)[0])))
    assert list(fact["data"]) == ["scope", "key", "text", "evidence", "confidence", "run", "origin"]


def test_the_lead_reads_the_board_alone_whatever_branch_the_run_starts_from(monkeypatch, tmp_path, fake_task_input):
    """The lead's digest came from the board and the branch's .conductor-code/repo_memory.json, which no pull
    request carries to main: a run from main and a follow-up read different knowledge. Now both read the board,
    and nothing is written to the branch."""
    _iso(monkeypatch, tmp_path)
    from swarm.memory import repo_memory_read
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    git.git(repo, "commit", "--allow-empty", "-m", "base")
    retro.record([{"scope": "repo", "text": "parse() lives in parser.py and the CLI imports it", "evidence": "e"},
                  {"scope": "repo", "text": "an evaluator re-runs the red checks before it accepts a round",
                   "evidence": "e", "roles": ["evaluator"]}],
                 repo=retro.repo_key(repo), languages=[], host_name=retro.host(), run="r1")
    on_main = repo_memory_read(fake_task_input(repoPath=repo, description="Add a CLI flag and re-run the red checks")).output_data
    git.git(repo, "checkout", "-b", "follow-up")
    os.makedirs(os.path.join(repo, ".conductor-code"))
    with open(os.path.join(repo, ".conductor-code", "repo_memory.json"), "w") as fh:
        json.dump({"lessons": [{"text": "a lesson only this branch carries"}]}, fh)
    follow_up = repo_memory_read(fake_task_input(repoPath=repo, description="Add a CLI flag and re-run the red checks")).output_data
    assert on_main["digest"] == follow_up["digest"] and "parse() lives in parser.py" in on_main["digest"]
    assert "only this branch carries" not in follow_up["digest"]
    assert "re-runs the red checks" in on_main["evaluatorDigest"] and "re-runs the red checks" not in on_main["digest"]
    # What each was handed is declared for the session it goes to (the workflows pass it as learningsGiven).
    ids = {x["text"]: x["id"] for x in retro.everything()}
    assert on_main["leadGiven"] == {"role": "lead", "ids": [ids["parse() lives in parser.py and the CLI imports it"]]}
    assert on_main["evaluatorGiven"]["role"] == "evaluator" and len(on_main["evaluatorGiven"]["ids"]) == 2
    assert git.git(repo, "status", "--porcelain").stdout.strip() == "?? .conductor-code/"  # nothing else written


def _process_list(repo="/mine"):
    return retro.lists(repo=repo, languages=[], host_name="h")[("process", "*")]


def test_a_retrospective_merges_a_list_past_its_limit_and_no_learning_is_lost(monkeypatch, tmp_path, fake_task_input):
    """A list shrinks only by merging or by a project's learning moving to that project's list. Given both jobs,
    three of three live retrospectives merged nothing (b17ed449: "cannot be safely merged"), so a list the
    retrospective leaves past its limit goes to a second agent whose only job it is. A learning that `replaces`
    others is recorded first and only then are the ones it names withdrawn; every learning nothing replaced is
    still read; one that cannot be recorded withdraws nothing."""
    _iso(monkeypatch, tmp_path)
    monkeypatch.setitem(retro.LIMITS, "process", 10)  # the mechanism, at the limit this test was written for
    texts = ([f"the reviewer of a Go item must run go build before accepting, case {n}" for n in range(4)]
             + [f"pin the shared API signature number {n} in every brief that uses it" for n in range(8)])
    for n, text in enumerate(texts):
        retro.record([{"scope": "process", "text": text, "evidence": "e"}], repo="/redis" if n < 6 else "/calc",
                     languages=[], host_name="h", run=f"r{n}")
    ids = {x["text"]: x["id"] for x in _process_list()}
    listing = retro.on_file(retro.lists(repo="/mine", languages=[], host_name="h"), repo="/mine")
    assert listing.splitlines()[0] == "process list: 12 on file, limit 10"
    assert f"- {ids[texts[0]]} (from redis): {texts[0]}" in listing and f"- {ids[texts[11]]} (from calc): " in listing

    # The retrospective's own pass records what the run taught and reports the list it leaves past its limit,
    # with the listing the second agent reads.
    from swarm.retro import retro_record
    first = retro_record(fake_task_input(runId="run-m", repoKey="/mine", languages=[], host="h", retro={"structured": {
        "summary": "delivered", "learnings": [{"scope": "repo", "text": "slug.py keeps digits in a slug", "evidence": "e"}]}})).output_data
    assert first["recorded"] == 1 and first["mergeNeeded"] == "yes" and first["lists"] == {"repo": 1, "process": 12}
    assert first["mergeContext"]["lists"].splitlines()[0] == "process list: 12 on file, limit 10" and "slug.py" not in first["mergeContext"]["lists"]
    assert bb.read_facts("run-m", kind=retro.RETRO_KIND)[-1]["data"]["summary"] == "delivered"
    # The second pass only shortens lists: three reviewer cases become one rule; a learning that replaces nothing
    # is not recorded, nor one naming a learning that is no longer on file; the run's note stays the first pass's.
    rule = "A reviewer builds and runs an item's own check before accepting it; if what it depends on has not landed, it reports waiting."
    out = retro_record(fake_task_input(runId="run-m", repoKey="/mine", languages=[], host="h", mergeOnly=True, retro={"structured": {
        "summary": "process 12 -> 10", "learnings": [
            {"scope": "process", "text": rule, "evidence": "merges 3 learnings", "replaces": [ids[texts[0]], ids[texts[1]], ids[texts[2]]]},
            {"scope": "process", "text": "a lesson of the merging agent's own invention", "evidence": "e"}]}})).output_data
    assert out["recorded"] == 1 and out["merged"] == 3 and out["learnings"][0]["merges"] == [ids[t] for t in texts[:3]]
    stale = retro_record(fake_task_input(runId="run-other", repoKey="/mine", languages=[], host="h", mergeOnly=True, retro={"structured": {
        "summary": "read the list before run-m merged it", "learnings": [
            {"scope": "process", "text": "reviewers build first, and signatures are pinned", "evidence": "e",
             "replaces": [ids[texts[0]], ids[texts[3]]]}]}})).output_data
    assert stale["recorded"] == 0 and bb.read_facts("run-other", kind=retro.RETRO_KIND) == []
    assert [f["data"]["lists"] for f in bb.read_facts(retro.LEARNINGS_RUN, kind=retro.MERGE_KIND)] == [["process:*"]]
    assert out["mergeNeeded"] == "no" and out["lists"] == {"repo": 1, "process": 10}
    assert bb.read_facts("run-m", kind=retro.RETRO_KIND)[-1]["data"]["summary"] == "delivered"
    now = [x["text"] for x in _process_list()]
    assert now[0] == rule and set(now) == {rule} | set(texts[3:]) and len(now) == 10
    assert retro.over_limit(retro.lists(repo="/mine", languages=[], host_name="h")) == {}
    history = [f["data"] for f in bb.read_facts(retro.LEARNINGS_RUN, kind=retro.LEARNING_KIND)]
    assert all(any(d.get("text") == t and not d.get("op") for d in history) for t in texts[:3])  # kept in the store
    assert [d["into"] for d in history if d.get("op") == "retract"] == [retro.learning_id(rule)] * 3

    def merge(text, replaces, scope="process"):
        return retro.record([{"scope": scope, "text": text, "evidence": "e", "replaces": replaces}],
                            repo="/mine", languages=[], host_name="h", run="run-n", merge_only=True)

    # A retrospective's own learning corrects only the list it joins. Run 1d74e6bd's sharpened repository
    # learning named a process learning of unknown origin and was not recorded at all; it is recorded for its
    # run's repository, and the process learning stays for every other project.
    own = retro.record([{"scope": "repo", "text": "in /mine the reviewer runs make check", "evidence": "e",
                         "replaces": [ids[texts[3]]]}], repo="/mine", languages=[], host_name="h", run="run-n")
    assert own[0]["key"] == "/mine" and "merges" not in own[0] and texts[3] in {x["text"] for x in _process_list()}
    fixed = retro.record([{"scope": "process", "text": texts[3] + ", and go vet", "evidence": "e", "replaces": [ids[texts[3]]]}],
                         repo="/mine", languages=[], host_name="h", run="run-n")
    assert fixed[0]["merges"] == [ids[texts[3]]] and texts[3] not in {x["text"] for x in _process_list()}
    texts[3] = texts[3] + ", and go vet"
    ids[texts[3]] = retro.learning_id(texts[3])

    # Not recorded, so nothing it names is withdrawn: a merge too long to be one rule, and one worded as a
    # learning already withdrawn (which no run would read).
    assert merge("x" * (retro.MERGED_CHARS + 1), [ids[texts[4]], ids[texts[5]]]) == []
    assert merge(texts[0], [ids[texts[4]], ids[texts[5]]]) == []
    assert set(texts[3:]) <= {x["text"] for x in _process_list()}

    # A learning about one project leaves the list every project reads for that project's own list.
    moved = merge("Redis: signature 0 and 1 are Registry.Config() and Registry.Server()", [ids[texts[4]], ids[texts[5]]], "repo")
    assert moved[0]["key"] == "/redis" and moved[0]["origin"] == "/redis"
    assert [x["text"] for x in _relevant(repo="/redis", languages=[], host_name="h")][0].startswith("Redis: signature")
    assert not any("Redis: signature" in x["text"] for x in _relevant(repo="/mine", languages=[], host_name="h"))
    assert not {texts[4], texts[5]} & {x["text"] for x in _process_list()}
    # Two projects' learnings cannot move into one repository's list; kept word for word, a move still moves.
    assert merge("both projects pin their signatures", [ids[texts[3]], ids[texts[6]]], "repo") == []
    assert merge(texts[6], [ids[texts[6]]], "repo")[0]["key"] == "/calc"
    assert texts[6] not in {x["text"] for x in _process_list()} and texts[3] in {x["text"] for x in _process_list()}
    assert texts[6] in {x["text"] for x in _relevant(repo="/calc", languages=[], host_name="h")}
    # One answer may split a learning: the project's own part moves, the rule any project can use merges.
    split = retro.record([
        {"scope": "repo", "text": "calc: signature 2 is evaluate(expr, x) -> number", "evidence": "e", "replaces": [ids[texts[7]]]},
        {"scope": "process", "text": "Pin every shared signature in the plan before parallel items start.", "evidence": "e",
         "replaces": [ids[texts[7]], ids[texts[8]]]}], repo="/mine", languages=[], host_name="h", run="run-s", merge_only=True)
    assert [(x["scope"], x["key"], len(x["merges"]), x["origin"]) for x in split] == [
        ("repo", "/calc", 1, "/calc"), ("process", "*", 2, "")]  # a merged rule is no one project's
    assert not {texts[7], texts[8]} & {x["text"] for x in _process_list()}
    withdrawn = [d for d in (f["data"] for f in bb.read_facts(retro.LEARNINGS_RUN, kind=retro.LEARNING_KIND)) if d.get("op") == "retract"]
    assert len([d for d in withdrawn if d["text"] == texts[7]]) == 1


def test_the_retrospective_is_shown_the_lists_on_file_and_may_replace(monkeypatch, tmp_path, fake_task_input):
    _iso(monkeypatch, tmp_path)
    from swarm import retro as sr
    _seed_run("run-lists")
    monkeypatch.setattr(sr, "_workflow", lambda wid, tasks=False: _wf(wid))
    monkeypatch.setattr(sr, "task_failures", lambda wid: [])
    monkeypatch.setattr(retro, "host", lambda: "h")
    retro.record([{"scope": "environment", "text": "node 26 shadows jsdom localStorage; install a shim", "evidence": "e"}],
                 repo="/other", languages=[], host_name="h", run="o1")
    task = fake_task_input(runId="run-lists", repoPath=str(tmp_path), verdict="DELIVERED")
    task.workflow_instance_id = "retro-L"
    out = sr.retro_evidence(task).output_data
    prior = out["promptContext"]["priorSection"]
    assert prior.startswith("Learnings on file for the lists this run reads:\nenvironment h list: 1 on file, limit 5\n")
    assert f"- {retro.learning_id('node 26 shadows jsdom localStorage; install a shim')} (from other): node 26" in prior
    assert out["schema"]["properties"]["learnings"]["items"]["properties"]["replaces"]["type"] == "array"
    prompts = os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts")
    prompt = open(os.path.join(prompts, "retrospective.md")).read()
    assert "{{priorSection}}" in prompt and "`replaces`" in prompt
    # The workflow sends a list left past its limit to the agent whose only job it is, and records only its merges.
    wf = json.load(open(os.path.join(WF, "run_retrospective.json")))
    case = next(t for t in wf["tasks"] if t["taskReferenceName"] == "retro_gate")["decisionCases"]["no"]
    gate = next(t for t in case if t["taskReferenceName"] == "merge_gate")
    assert gate["type"] == "SWITCH" and gate["inputParameters"] == {"mergeNeeded": "${record.output.mergeNeeded}"}
    agent, record = gate["decisionCases"]["yes"]
    assert agent["inputParameters"]["templateKey"] == "learnings_merge" and agent["optional"] is True
    assert agent["inputParameters"]["promptContext"] == "${record.output.mergeContext}"
    assert record["name"] == "retro_record" and record["inputParameters"]["mergeOnly"] is True
    assert record["inputParameters"]["retro"] == "${merge_agent.output}"
    assert "{{lists}}" in open(os.path.join(prompts, "learnings_merge.md")).read()


def test_environment_learnings_survive_the_machines_network_name_changing(monkeypatch, tmp_path):
    """macOS reports a host name that follows the network: one machine answered `workstation.local`, later `Mac`, and
    the 11 environment learnings keyed `workstation.local` reached no agent. The key is the name the machine's owner
    gave it, and a learning filed under the earlier spelling is still this machine's."""
    import plistlib
    _iso(monkeypatch, tmp_path)
    prefs = tmp_path / "preferences.plist"
    prefs.write_bytes(plistlib.dumps({"System": {"Network": {"HostNames": {"LocalHostName": "Workstation"}}}}))
    monkeypatch.setattr(retro, "_MAC_PREFERENCES", str(prefs))
    monkeypatch.setattr(retro.sys, "platform", "darwin")
    monkeypatch.setattr(retro.socket, "gethostname", lambda: "Mac")
    assert retro.host() == "workstation"
    bb.post_fact(retro.LEARNINGS_RUN, "retrospective:old", retro.LEARNING_KIND,  # as the first store holds them
                 {"scope": "environment", "key": "workstation.local", "text": "Java 25 needs the byte buddy flag", "run": "old"})
    written = retro.record([{"scope": "environment", "text": "node 26 shadows jsdom localStorage", "evidence": "e"}],
                           repo="/r", languages=[], host_name=retro.host(), run="new")
    assert written[0]["key"] == "workstation"
    read = [x["text"] for x in _relevant(repo="/elsewhere", languages=[], host_name=retro.host())]
    assert read == ["node 26 shadows jsdom localStorage", "Java 25 needs the byte buddy flag"]
    assert _relevant(repo="/elsewhere", languages=[], host_name="another-machine") == []
    # No readable preferences (any other system, or a locked-down macOS): the network's name, same key form.
    monkeypatch.setattr(retro, "_MAC_PREFERENCES", str(tmp_path / "absent.plist"))
    monkeypatch.setattr(retro.socket, "gethostname", lambda: "Build-7.example.com")
    assert retro.host() == "build-7"


def test_language_learnings_filed_under_a_framework_reach_runs_on_the_language(monkeypatch, tmp_path):
    """The retrospective names the language freely. Filed as written, `javascript/react`, `react testing library`
    and `java / spring mockmvc` matched no run's detected languages: 12 of the first store's 24 language learnings
    were never read. Each is filed, and read, under the language `detect_languages` gives a run."""
    _iso(monkeypatch, tmp_path)
    assert [retro.language_key(x) for x in ("JavaScript/React (Vitest + Testing Library)", "react testing library",
                                             "react / material ui", "java / spring mockmvc", "Java/Spring Boot",
                                             "Go", "C#", "typescript", "bash", "", None)] == [
        "javascript", "javascript", "javascript", "java", "java", "go", "csharp", "typescript", "bash", "", ""]
    bb.post_fact(retro.LEARNINGS_RUN, "retrospective:old", retro.LEARNING_KIND,  # as the first store holds them
                 {"scope": "language", "key": "react/material ui", "text": "wrap the MUI chip label slot", "run": "old"})
    written = retro.record([{"scope": "language", "language": "Java / Spring MockMvc", "evidence": "e",
                             "text": "assert the whole JSON body with content().json(expected, true)"},
                            {"scope": "language", "evidence": "e",  # no language named: the run's first
                             "text": "run go vet before go test"}],
                           repo="/r", languages=["go", "java"], host_name="h", run="new")
    assert [x["key"] for x in written] == ["java", "go"]
    assert [x["text"] for x in _relevant(repo="/x", languages=["javascript"], host_name="h")] == [
        "wrap the MUI chip label slot"]
    assert [x["text"] for x in _relevant(repo="/x", languages=["java"], host_name="h")] == [
        "assert the whole JSON body with content().json(expected, true)"]
    assert _relevant(repo="/x", languages=["python"], host_name="h") == []
    # A repository of subsystems keeps each build file one level down (backend/pom.xml, frontend/package.json):
    # read at the root alone it had no language, so none of the above reached its runs.
    repo = tmp_path / "usrmgmt"
    for path in ("backend/pom.xml", "frontend/package.json", "frontend/node_modules/x.json", "node_modules/go.mod",
                 ".cc-cache/Cargo.toml", "start.sh"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("")
    assert retro.detect_languages(str(repo)) == ["java", "javascript"]
    monkeypatch.setattr(retro, "host", lambda: "h")
    assert "MUI chip label" in learning_brief(str(repo), role="implementer") and "content().json" in learning_brief(str(repo), role="implementer")
    assert retro.detect_languages(str(tmp_path / "absent")) == []


def test_a_list_is_sent_for_merging_once_and_again_only_when_it_has_grown(monkeypatch, tmp_path, fake_task_input):
    """Six retrospectives that finished together each paid for a merge of the same lists, and three of the answers
    named learnings another had already merged (run c2e30bd2 and the five caught up with it). The first to record
    takes the list; the others, and every later one, send it again only once it has grown by half its limit, so a
    list an agent read through and left a little long is not paid for after every run."""
    _iso(monkeypatch, tmp_path)
    monkeypatch.setitem(retro.LIMITS, "process", 10)  # the mechanism, at the limit this test was written for
    from swarm.retro import retro_record

    def retrospective(run, texts, **extra):
        return retro_record(fake_task_input(runId=run, repoKey="/mine", languages=[], host="h", retro={"structured": {
            "summary": "s", "learnings": [{"scope": "process", "text": t, "evidence": "e", **extra} for t in texts]}},
            **({"mergeOnly": True} if extra else {}))).output_data

    assert retrospective("r0", [f"general process rule number {n} for every plan" for n in range(10)])["mergeNeeded"] == "no"
    first = retrospective("r1", ["the eleventh rule takes the list past its limit"])
    assert first["mergeNeeded"] == "yes" and first["lists"] == {"process": 11}
    beside = retrospective("r2", ["a rule from a retrospective that finished beside it"])
    assert beside["mergeNeeded"] == "no" and beside["mergeContext"] == {} and beside["lists"] == {"process": 12}
    # The agent's answer is recorded: one rule for two. The list is still long, and it is not sent again for that,
    # nor for the rule the answer itself added.
    two = [x["id"] for x in _process_list()[-2:]]
    answer = retrospective("r1", ["rules number 0 and 1 for every plan, as one"], replaces=two)
    assert answer["recorded"] == 1 and answer["lists"] == {"process": 11} and answer["mergeNeeded"] == "no"
    assert retrospective("r3", ["one more rule after the merge"])["mergeNeeded"] == "no"
    grown = retrospective("r4", [f"a later run's rule number {n} about briefs" for n in range(4)])
    assert grown["mergeNeeded"] == "yes" and grown["lists"] == {"process": 16}
    # Nothing waits unread meanwhile: a run reads the whole list.
    assert len(_relevant(repo="/mine", languages=[], host_name="h")) == 16



class _FakePostgres(bb._LocalBackend):
    """Stands in for the Postgres store: same keys and bytes, kept in a folder of its own."""
    made: list = []

    def __init__(self, dsn):
        super().__init__(os.path.join(self.root_dir, "pg"))
        self.dsn, self.cache_id, self.ran = dsn, f"pg:{dsn}", []
        _FakePostgres.made.append(self)

    def execute(self, ddl):
        self.ran.append(ddl)


def _fake_postgres(monkeypatch, tmp_path):
    _FakePostgres.root_dir, _FakePostgres.made = str(tmp_path), []
    monkeypatch.setattr(bb, "_PostgresBackend", _FakePostgres)
    monkeypatch.setattr(bb, "_PG", {})


def _learning_files(root):
    folder = os.path.join(root, "facts", retro.LEARNINGS_RUN, "learning")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_the_learnings_are_kept_in_postgres_and_each_runs_board_stays_in_files(monkeypatch, tmp_path):
    """One setting moves the learnings board, and only that board: a run's own facts are written constantly by
    its agents and stay where the blackboard keeps them."""
    _iso(monkeypatch, tmp_path)
    _fake_postgres(monkeypatch, tmp_path)
    board = str(tmp_path / "board")
    monkeypatch.setenv(retro.STORE_ENV, "postgresql://db/factory")
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: [])
    retro.record([{"scope": "repo", "text": "pin the exact stderr format in the briefs", "evidence": "e"}],
                 repo="/mine", languages=[], host_name="h", run="r1")
    retro.note_merge({("process", "*"): []}, by="retrospective:r1")
    bb.post_fact("r1", "harness", "dispatch", {"item": "parser"})
    assert len(_FakePostgres.made) == 1  # one store per process, however many calls
    assert len(_learning_files(str(tmp_path / "pg"))) == 1 and _learning_files(board) == []
    assert sorted(os.listdir(os.path.join(tmp_path, "pg", "facts", retro.LEARNINGS_RUN))) == ["learning", "merge_pass"]
    assert os.listdir(os.path.join(board, "facts")) == ["r1"]  # the run's board: files
    assert "pin the exact stderr format" in learning_brief("/mine", role="implementer")
    retro.retract("pin the exact stderr format in the briefs", by="human:ops@example.com")
    assert retro.everything() == [] and learning_brief("/mine", role="implementer") == ""
    # Without the setting the same calls use the blackboard's own store.
    monkeypatch.delenv(retro.STORE_ENV)
    assert retro.store() is None
    retro.record([{"scope": "process", "text": "state the acceptance command in every brief", "evidence": "e"}],
                 repo="/mine", languages=[], host_name="h", run="r2")
    assert len(_learning_files(board)) == 1 and len(_learning_files(str(tmp_path / "pg"))) == 2


def test_the_learnings_work_with_no_postgres_at_all(monkeypatch, tmp_path):
    """Postgres is optional (AGENTS.md, Postgres Policy): with no setting the learnings are files, and nothing
    on that path loads the Postgres driver, so a machine without it records, reads and reports as before."""
    import sys
    _iso(monkeypatch, tmp_path)
    monkeypatch.setitem(sys.modules, "psycopg", None)  # any import of the driver now fails
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: [])
    retro.record([{"scope": "process", "text": "state the acceptance command in every brief", "evidence": "e"},
                  {"scope": "repo", "text": "slug.py keeps digits in a slug", "evidence": "e"}],
                 repo="/mine", languages=[], host_name="h", run="r1")
    retro.retract("slug.py keeps digits in a slug", by="human:ops@example.com")
    retro.note_merge({("process", "*"): []}, by="retrospective:r1")
    assert retro.store() is None
    assert [x["text"] for x in retro.everything()] == ["state the acceptance command in every brief"]
    assert "state the acceptance command" in learning_brief("/mine", role="implementer")
    assert retro.store_info() == {"ok": True, "where": f"files under {tmp_path / 'board'}", "live": 1}
    assert len(_learning_files(str(tmp_path / "board"))) == 3


def test_copying_the_learnings_to_postgres_is_exact_and_can_be_repeated(monkeypatch, tmp_path):
    """The copy is made before the setting is switched on, so no run reads an empty store; it leaves the files as
    they are and copies nothing twice."""
    _iso(monkeypatch, tmp_path)
    _fake_postgres(monkeypatch, tmp_path)
    board, pg = str(tmp_path / "board"), str(tmp_path / "pg")
    retro.record([{"scope": "process", "text": f"process rule number {n} for briefs", "evidence": "e"} for n in range(4)],
                 repo="/mine", languages=[], host_name="h", run="r1")
    retro.retract("process rule number 0 for briefs", by="human:ops@example.com")
    retro.note_merge({("process", "*"): []}, by="retrospective:r1")
    on_files = retro.everything()
    done = retro.to_postgres("postgresql://db/factory")
    assert done == {"facts": 6, "copied": 6, "live": 3}
    for name in _learning_files(board):
        path = os.path.join("facts", retro.LEARNINGS_RUN, "learning", name)
        assert open(os.path.join(board, path), "rb").read() == open(os.path.join(pg, path), "rb").read()
    assert _FakePostgres.made[0].ran == [retro.VIEW_SQL]
    retro.record([{"scope": "process", "text": "one more rule recorded before the switch", "evidence": "e"}],
                 repo="/mine", languages=[], host_name="h", run="r2")
    assert retro.to_postgres("postgresql://db/factory") == {"facts": 7, "copied": 1, "live": 4}
    monkeypatch.setenv(retro.STORE_ENV, "postgresql://db/factory")
    assert [x["text"] for x in retro.everything()][1:] == [x["text"] for x in on_files]
    info = retro.store_info()
    assert info == {"ok": True, "where": "Postgres database factory on db:5432", "live": 4}
    monkeypatch.delenv(retro.STORE_ENV)
    assert retro.store_info() == {"ok": True, "where": f"files under {board}", "live": 4}


def test_the_learnings_view_shows_what_runs_read(monkeypatch, tmp_path):
    """Against a real Postgres (``SWARM_TEST_PG_DSN``): the view's ``live`` rows and ids are the learnings
    ``everything`` returns, and a merged learning names the one that carries it."""
    import pytest
    dsn = os.environ.get("SWARM_TEST_PG_DSN")
    if not dsn:
        pytest.skip("SWARM_TEST_PG_DSN not set; the learnings view is not exercised")
    import psycopg
    _iso(monkeypatch, tmp_path)
    monkeypatch.setattr(bb, "_PG", {})
    wipe = "DELETE FROM swarm_blackboard WHERE cid = %s"
    with psycopg.connect(dsn, autocommit=True) as conn:
        bb.postgres(dsn)
        conn.execute(wipe, (retro.LEARNINGS_RUN,))
        try:
            retro.record([{"scope": "process", "text": f"Process rule number {n}: state the command!", "evidence": "e"}
                          for n in range(3)], repo="/mine", languages=[], host_name="h", run="r1")
            retro.record([{"scope": "repo", "text": "slug.py keeps digits in a slug", "evidence": "e"}],
                         repo="/mine", languages=[], host_name="h", run="r1")
            first = {x["text"]: x["id"] for x in retro.everything()}
            retro.record([{"scope": "process", "text": "State the acceptance command in every brief.", "evidence": "e",
                           "replaces": [first["Process rule number 0: state the command!"],
                                        first["Process rule number 1: state the command!"]]}],
                         repo="/mine", languages=[], host_name="h", run="r2", merge_only=True)
            retro.retract("slug.py keeps digits in a slug", by="human:ops@example.com")
            assert retro.to_postgres(dsn)["live"] == 2
            monkeypatch.setenv(retro.STORE_ENV, dsn)
            live = retro.everything()
            rows = conn.execute("SELECT id, scope, list, text, live, merged_into, withdrawn_by FROM learnings").fetchall()
            assert {(r[0], r[1], r[2], r[3]) for r in rows if r[4]} == {(x["id"], x["scope"], x["key"], x["text"]) for x in live}
            assert len(rows) == 5
            gone = {r[3]: r for r in rows if not r[4]}
            merged = next(x["id"] for x in live if x["text"].startswith("State the acceptance"))
            assert gone["Process rule number 0: state the command!"][5] == merged
            assert gone["slug.py keeps digits in a slug"][5:] == (None, "human:ops@example.com")
            # A learning recorded with the setting on is in the view at once.
            retro.record([{"scope": "environment", "text": "go 1.26 is the toolchain on this host", "evidence": "e"}],
                         repo="/mine", languages=[], host_name="h", run="r3")
            assert conn.execute("SELECT count(*) FROM learnings WHERE live").fetchone()[0] == 3
            retro.record([{"scope": "process", "text": "a reviewer opens the item's tests before its code",
                           "evidence": "e", "roles": ["reviewer"], "framework": "JUnit"}],
                         repo="/mine", languages=[], host_name="h", run="r4")
            assert conn.execute("SELECT roles, framework FROM learnings WHERE text LIKE 'a reviewer opens%'"
                                ).fetchone() == (["reviewer"], "junit")
        finally:
            conn.execute(wipe, (retro.LEARNINGS_RUN,))


def test_every_list_gets_its_share_of_the_prompt_and_the_process_list_is_never_cut_off():
    # Filled list by list, the repository's first, the cap cut the process list: crm's agents read 0 of its 15 rules.
    from common import retrospective as R
    rule = lambda scope, n: {"scope": scope, "key": "k", "kind": "works", "text": f"When {scope} {n}, do it, because " + "x" * 200}
    run_lists = {("repo", "/r"): [rule("repo", n) for n in range(40)], ("language", "javascript"): [rule("language", n) for n in range(8)],
                 ("process", "*"): [rule("process", n) for n in range(15)]}
    picked = R.fair_share(run_lists, 6000)
    by = {s: sum(1 for x in picked if x["scope"] == s) for s in ("repo", "language", "process")}
    assert by["process"] >= 7 and by["language"] >= 7 and by["repo"] < 40
    assert len(R.digest(picked)) <= 6000
    # Everything fits: everything is carried, in list order.
    assert R.fair_share(run_lists, 10**6) == [x for items in run_lists.values() for x in items]


def test_a_build_run_reads_the_lessons_of_its_kind_of_product(monkeypatch, tmp_path):
    # Domain lists were read only on trees a product team had shaped: a Redis clone built from a plain request read
    # none of what earlier Redis builds learned (2026-11-21 review).
    _iso(monkeypatch, tmp_path)
    retro.record([{"scope": "domain", "kind": "fails", "text": "When a Redis clone persists, write the AOF before replying, "
                   "because acknowledged writes were lost on restart", "evidence": "e"}],
                 repo="/old", languages=[], host_name="h", run="r1", domain="redis")
    tree = str(tmp_path / "new")
    os.makedirs(tree)
    # Before the lead names it: the request's word picks a domain already on file; a word with none on file picks none.
    assert retro.domain_for(tree, "Build a Redis clone with persistence") == "redis"
    assert retro.domain_for(tree, "build a chat server") == ""
    # The lead's plan names it; the tree keeps it, and a product team's word is never replaced.
    from common import product
    assert product.write_domain(tree, "redis", keep=True) == "redis" and retro.domain_of(tree) == "redis"
    assert product.write_domain(tree, "key-value store", keep=True) == "redis"
    assert retro.domain_for(tree, "anything") == "redis"


# The audit of the 32 learnings on file (2026-12-07): each kind of learning not worth keeping, word for word.
_THRESHOLD = ("When more than one check or spec guards the same numeric threshold, give each one inputs straddling the "
              "boundary (one just below, one at/above), not only the primary check, because fixing one leaves a sibling "
              "that still passes a wrong threshold.")
_SOUND = {"scope": "language", "language": "java", "kind": "fails", "evidence": "run 5c10e4cf round 3",
          "text": "When a production change switches which collaborator method is called (e.g. getLatestWorkflowDef -> "
                  "getActiveOrLatestWorkflowDef), the same item must grep for every existing test that stubs the old "
                  "method and add the new stub, because Mockito returns empty for an unstubbed method.",
          "roles": ["implementer", "reviewer"], "framework": "Mockito", "repeats": "", "audience": "agent",
          "restates": False, "conflicts": ""}


def test_the_retrospective_records_only_learnings_worth_keeping(monkeypatch, tmp_path):
    """A repeat of a learning on file (one the retrospective names, or one it cites without replacing it), advice
    for the operator, a restatement of the run's request and a rule against an agent's prompt are refused, each
    with its reason; a sound learning is recorded with the roles and framework it names."""
    _iso(monkeypatch, tmp_path)
    run = dict(repo="/example-project", languages=["java"], host_name="h")
    retro.record([{"scope": "process", "text": _THRESHOLD, "evidence": "run baac115f", "roles": ["check-author"]}],
                 run="baac115f", **run)
    on_file = retro.learning_id(_THRESHOLD)
    checks = {"repeats": "", "audience": "agent", "restates": False, "conflicts": ""}
    refused: list = []
    written = retro.record([
        {**checks, "scope": "process", "kind": "miss", "evidence": "run c98ed14e", "repeats": on_file,
         "text": "When a fix's correctness hinges on a numeric threshold, add a permanent test case at threshold-1 and "
                 "at threshold to the test class."},
        {**checks, "scope": "process", "kind": "miss", "evidence": f"confirms {on_file}: the sibling spec was missed",
         "text": "When a spec guards a threshold that a unit test also guards, give the spec boundary inputs too."},
        {**checks, "scope": "process", "kind": "fails", "evidence": "run 2158a554 terminated at intake",
         "text": "When starting a run, do not point intake at a Jira link; swarm intake only accepts a GitHub issue, "
                 "pull request, or repository link."},
        {**checks, "scope": "process", "kind": "fails", "evidence": "run 2158a554", "audience": "operator",
         "text": "Give every run a GitHub link or a local checkout path, never a link to an issue tracker."},
        {**checks, "scope": "language", "language": "go", "kind": "works", "evidence": "run 4f9e6556", "restates": True,
         "text": "When building a Go CLI, use the standard library only and gate acceptance on go vet and go test."},
        {**checks, "scope": "process", "kind": "miss", "evidence": "run 9e520003",
         "text": "When a check is still red at remeasure after an item claims to have fixed it, do not let the review "
                 "accept it on reading alone; require the item to show the actual check command returning green."},
        {**checks, "scope": "process", "kind": "miss", "evidence": "run 9e520003",
         "conflicts": "Do not run tests: neither test suites nor the acceptance checks",
         "text": "When an item's fix is disputed, its reviewer confirms it by running the item's own test class."},
        _SOUND], run="c98ed14e", refused=refused, **run)
    assert [w["text"] for w in written] == [_SOUND["text"]]
    assert written[0]["roles"] == ["implementer", "reviewer"] and written[0]["framework"] == "mockito"
    assert [r["reason"].split(":")[0] for r in refused] == [
        f"repeats {on_file}, on file", f"repeats {on_file}, on file",
        "advice for the operator, not for an agent in a run", "advice for the operator, not for an agent in a run",
        "restates the run's request", "contradicts an agent's prompt", "contradicts an agent's prompt"]
    assert [x["text"] for x in retro.everything()] == [_SOUND["text"], _THRESHOLD]


def test_a_rule_about_one_codebase_filed_for_every_project_is_filed_under_it(monkeypatch, tmp_path):
    """Three of the 32 learnings on file were filed under a scope every project reads while naming one codebase.
    One that says it is about this repository is filed under the repository; the merging pass, which moves
    learnings between lists itself, is left as it is."""
    _iso(monkeypatch, tmp_path)
    text = ("When writing a Gradle task path for a check in this repo, name the subproject as "
            "`:example-project-<module>:`, because settings.gradle renames every child.")
    written = retro.record([{"scope": "process", "kind": "fails", "text": text, "evidence": "run b184d754",
                             "roles": ["check-author", "lead"], "framework": "gradle"}],
                           repo="/example-project", languages=["java"], host_name="h", run="b184d754")
    assert [(w["scope"], w["key"]) for w in written] == [("repo", "/example-project")]
    assert retro.lists(repo="/elsewhere", languages=["java"], host_name="h")[("process", "*")] == []


def test_a_merged_learning_is_for_the_roles_of_what_it_carries(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    run = dict(repo="/r", languages=[], host_name="h")
    retro.record([{"scope": "process", "text": "check authors run each new check against a mutant first",
                   "evidence": "e", "roles": ["check-author"]},
                  {"scope": "process", "text": "verifiers run each boundary probe against a mutant first",
                   "evidence": "e", "roles": ["verifier"]}], run="r1", **run)
    ids = [x["id"] for x in retro.everything()]
    merged = retro.record([{"scope": "process", "text": "Run every new check or probe against a mutant before "
                            "trusting it.", "evidence": "e", "replaces": ids}], run="r2", merge_only=True, **run)
    assert merged[0]["roles"] == ["check-author", "verifier"]
    shown = retro.on_file(retro.lists(repo="/x", languages=[], host_name="h"), repo="/x")
    assert f"- {retro.learning_id(merged[0]['text'])} [for check-author, verifier]: Run every new check" in shown


def test_the_jira_link_learning_is_withdrawn_and_reaches_no_run(monkeypatch, tmp_path):
    """The one learning found out of date (2026-12-07 audit): intake refuses a Jira link at launch since then, and
    the learning only ever told the operator what to do. It is withdrawn by its id and no agent reads it again."""
    _iso(monkeypatch, tmp_path)
    jira = ("When starting a run, do not point intake at a Jira link; swarm intake only accepts a GitHub issue, pull "
            "request, or repository link, or a local checkout path plus the request as text. A Jira URL terminates "
            "the run at intake before any item runs.")
    bb.post_fact(retro.LEARNINGS_RUN, "retrospective:2158a554", retro.LEARNING_KIND,
                 {"scope": "process", "key": "*", "text": jira, "evidence": "e", "confidence": "high", "run": "2158a554"})
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: [])
    assert "Jira" in learning_brief("/mine", role="lead")
    assert retro.retract_id(retro.learning_id(jira), by="human:out of date") == jira
    assert retro.everything() == [] and learning_brief("/mine", role="lead") == ""
    assert retro.retract_id(retro.learning_id(jira), by="human:again") == ""


def test_a_deploy_by_its_recipe_that_deployed_cleanly_has_no_retrospective():
    """Its report is always set, so every deploy ran a retrospective session, the only model call of a recipe deploy."""
    from swarm.retro import clean_deploy
    wf = {"workflowName": "deploy", "tasks": [{"taskType": "deploy_build"}, {"taskType": "deploy_settle"}]}
    assert clean_deploy(wf, {"verdict": "DEPLOYED"})
    assert not clean_deploy(wf, {"verdict": "ROLLED_BACK"})
    assert not clean_deploy(wf, {"verdict": "DEPLOYED", "taskFailures": [{"task": "build"}]})
    assert not clean_deploy({**wf, "tasks": wf["tasks"] + [{"taskType": "coding_agent"}]}, {"verdict": "DEPLOYED"})
    assert not clean_deploy({**wf, "workflowName": "swarm"}, {"verdict": "DEPLOYED"})
