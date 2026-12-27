"""Live evaluation of solo and team planning against disposable repositories."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))

CASES = {
    "technical": (
        "swarm_plan",
        "Rename the private Python helper _parse to _parse_row and update its caller. Preserve all public behavior.",
        {"rows.py": "def _parse(line): return line.strip()\ndef read(line): return _parse(line)\n"},
    ),
    "specified": (
        "swarm_plan",
        "Implement only the export operation specified in product/brief.md.",
        {
            "product/brief.md": "Support agents export cases via python3 cases.py. Read lines on stdin. Write every line exactly as supplied, in input order, including duplicates. Empty input produces zero bytes. Exit 0. No flags, header or other features."
        },
    ),
    "inferred": (
        "swarm_plan",
        "Build a small mobile-friendly page for a dispatcher to pick the next overdue delivery from a queue. Use the supplied theme. No backend.",
        {
            ".ux-theme/pages/queue.html": "<main><h1>Dispatch</h1><ul class='queue'></ul></main>",
            ".ux-theme/GUIDE.md": "Use the queue blueprint with a dense single-column list. Use text labels for priority.",
        },
    ),
    "partial": (
        "swarm_review_design",
        "Design the import result for a support agent using this CLI. Keep the specified format. Decide how an agent should locate an invalid row.",
        {
            "product/brief.md": "Use python3 import.py. Accept CSV on stdin. Write the accepted count on stdout. Any invalid input exits 2. No additional commands.",
            "design/architecture.md": "Parser owns row validation. CLI owns diagnostics and output.",
        },
    ),
}


async def exercise(root, case):
    from common import capabilities, coding_agent, context_pack, experience, templating
    from coding_agent.tasks import _starting_pack
    from swarm.tasks import PLAN_SCHEMA, INTEGRATE_SCHEMA, assemble_plan, swarm_authoring
    from conductor.client.http.models.task import Task

    key, request, files = CASES[case]
    run = str(uuid.uuid4())
    print(case, key, run, flush=True)
    work = root / case
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    for setting, value in (("user.name", "Evaluation"), ("user.email", "test@example.org")):
        subprocess.run(["git", "config", "--local", setting, value], cwd=work, check=True)
    for name, body in files.items():
        path = work / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(body)
    subprocess.run(["git", "add", "."], cwd=work, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Evaluation", "-c", "user.email=test@example.org", "commit", "-qm", "base"],
        cwd=work,
        check=True,
    )
    ctx = dict(
        request=request,
        branch="main",
        specGuide="Use none",
        designGuide="No design files needed",
        verifyGuide="Use no verifiers",
        maxRung=1,
        ladder="0, 1",
    )
    if key == "swarm_review_design":
        ctx["designs"] = "Parser validates CSV. CLI displays accepted count. Invalid input handling is open."
    wt = str(work)
    prompt = templating.resolve_prompt_details(
        "", template="", template_key=key, context=ctx, worktree=wt
    ).prompt
    prompt += experience.guidance(wt, key, {})
    prompt = context_pack.fill_prompt(prompt, _starting_pack(wt, ctx, key), ctx)
    prompt += capabilities.planning_history(wt)
    schema = PLAN_SCHEMA if key == "swarm_plan" else INTEGRATE_SCHEMA
    result = await coding_agent.run_coding_agent(
        prompt,
        usage_run=run,
        worktree=wt,
        session_inputs={"templateKey": key},
        tools=capabilities.PLANNING_TOOLS,
        allowed_tools=capabilities.PLANNING_TOOLS,
        web=True,
        planning=True,
        model="claude-haiku-4-5",
        backend="claude",
        skills="none",
        setting_sources=[],
        output_schema=schema,
        max_budget_usd=1.0,
    )
    plan = result.get("structured") or {}
    assert result.get("ok"), result.get("error")
    if key == "swarm_review_design":
        plan = assemble_plan([], plan)
    intent = plan["experience"]
    tools = [tool for turn in result.get("turns", []) for tool in turn.get("tools", [])]
    print(json.dumps({"experience": intent, "session": result["session_id"], "tools": tools}), flush=True)
    assert plan["checks"] and plan["items"]
    assert bool(intent["productConstraint"].strip()) == (case != "technical")
    assert bool(intent["productDecision"].strip()) == (case in ("inferred", "partial"))
    assert bool(intent["views"]) == (case == "inferred")
    assert not set(tools).intersection({"WebSearch", "WebFetch", "Bash"})
    if case == "specified":
        assert "duplicate" in json.dumps(plan).lower()
    if case == "partial":
        assert "stderr" in json.dumps(plan).lower() and "row" in json.dumps(plan["checks"]).lower()
    for name, body in files.items():
        if not name.startswith("design/"):
            assert (work / name).read_text() == body, name
    assert not [
        p for p in (work / "product").rglob("*") if p.is_file() and str(p.relative_to(work)) not in files
    ]
    assert not (work / ".cc-cache/product-design.json").exists()
    task = Task(
        task_id=str(uuid.uuid4()),
        workflow_instance_id=run,
        task_type="swarm_authoring",
        input_data={
            "workdir": wt,
            "plan": {"structured": plan},
            "description": request,
            "runId": run,
            "repoPath": wt,
            "specKind": "none",
        },
    )
    response = swarm_authoring(task)
    assert not response.reason_for_incompletion, response.reason_for_incompletion
    assert experience.load(wt) == intent
    for role in (
        "swarm_work",
        "swarm_author_check",
        "swarm_review_item",
        "swarm_evaluate",
        "architect_decide",
    ):
        text = experience.guidance(wt, role, {})
        assert intent["outcome"] in text
        if intent["productConstraint"]:
            assert intent["productConstraint"] in text
        if intent["productDecision"]:
            assert intent["productDecision"] in text
    print("PASS", case, flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            CSF_HOME=tmp,
            STATE_DIR=tmp + "/state",
            FACTORY_STORAGE="sqlite",
            FACTORY_PG_DSN="",
            SWARM_BLACKBOARD_PG_DSN="",
        )
        asyncio.run(exercise(Path(tmp).resolve(), args.case))
