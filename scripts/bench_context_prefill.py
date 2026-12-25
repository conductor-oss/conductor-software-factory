"""Compare fresh coding sessions on one revision. Run only with a trusted repository and case file."""
import argparse
import json
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common import context_pack


def trial(repo, model, case, predicted):
    kwargs = {"request": case["request"]} if predicted else {}
    with tempfile.TemporaryDirectory() as folder:
        verify = case.get("verify")
        task = case.get("architect")
        if verify or task:
            revision = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
            scratch = Path(folder) / "repo"
            subprocess.run(["git", "clone", "--quiet", "--no-local", str(repo), str(scratch)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(scratch), "checkout", "--quiet", "--detach", revision], check=True)
            repo = scratch
        started = time.monotonic()
        pack = context_pack.build(str(repo), **kwargs)
        instruction = "Implement the change and report the changed paths." if verify else "Respond concisely with source paths and concrete observations. Do not edit files."
        prompt = f"{pack}\n\nTask: {case['request']}\n{instruction}"
        schema_args = []
        if task:
            from common import codex, templating
            template = templating.resolve_prompt_details(task.get("prompt", ""), template=task.get("promptTemplate"),
                       template_key=task["templateKey"], context=task["promptContext"], worktree=str(repo)).prompt
            if "{{context}}" not in template:
                raise ValueError("recorded architect template does not use the starting pack")
            prompt = context_pack.fill_prompt(template, pack, task["promptContext"])
            schema = Path(folder) / "schema.json"
            schema.write_text(json.dumps(codex._strictify_schema(task["schema"])))
            schema_args = ["--output-schema", str(schema)]
        answer = Path(folder) / "answer"
        result = subprocess.run(["codex", "exec", "--ephemeral", "--ignore-user-config", "-m", model,
                                 "-c", 'model_reasoning_effort="medium"', "-c", "features.multi_agent=false",
                                 "-s", "workspace-write" if verify or task else "read-only", "-C", str(repo), *schema_args, "--json", "-o", str(answer), "-"],
                                input=prompt, text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(f"Codex exited with status {result.returncode} for {case['name']}")
        text = answer.read_text()
        seconds = time.monotonic() - started
        missing = [pattern for pattern in case.get("expect", []) if not re.search(pattern, text, re.I)]
        if task:
            from swarm import spec, tasks
            plan = json.loads(text)
            gate = spec.gate(str(repo), plan, case["specs"], case["design"], spec.existing_kind(str(repo)))
            if not gate["ok"]:
                missing.append("spec/design/check-level gate failed")
            if tasks.screen_problems(str(repo), plan) or tasks.contract_problems(str(repo), plan):
                missing.append("screen or hand-over contract failed")
            if not plan.get("items") or not (repo / ".cc/design.md").is_file():
                missing.append("missing work items or design contract")
        if verify and subprocess.run(verify, cwd=repo, capture_output=True).returncode:
            missing.append("behavior check failed")
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    usage = next((event.get("usage", {}) for event in reversed(events) if event.get("type") == "turn.completed"), {})
    return {"case": case["name"], "prefill": predicted, "seconds": round(seconds, 2), "packChars": len(pack),
            "commands": sum(event.get("type") == "item.completed" and event.get("item", {}).get("type") == "command_execution" for event in events),
            "usage": usage, "missingEvidence": missing}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="use a disposable checkout of a fixed commit")
    parser.add_argument("cases", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--min-speedup", type=float, default=2, help="required aggregate wall-clock speedup")
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text())
    for case in cases:
        if "taskInput" in case:
            task = json.loads((args.cases.parent / case["taskInput"]).read_text())
            if task["templateKey"] != "swarm_plan":
                parser.error("taskInput must be a swarm_plan coding-agent input")
            case.update(architect=task, request=task["promptContext"]["request"])
    if args.rounds < 1 or not cases or args.min_speedup <= 0:
        parser.error("positive rounds, at least one case and a positive target are required")
    ratios, passed = [], True
    totals = {False: 0.0, True: 0.0}
    for iteration in range(args.rounds):
        for index, case in enumerate(cases):
            pair = {}
            for predicted in ((False, True) if (index + iteration) % 2 == 0 else (True, False)):
                row = trial(args.repo.resolve(), args.model, case, predicted)
                print(json.dumps(row), flush=True)
                pair[predicted] = row["seconds"]
                totals[predicted] += row["seconds"]
                passed &= not row["missingEvidence"]
            ratios.append(pair[False] / pair[True])
    speedup = totals[False] / totals[True]
    met = speedup >= args.min_speedup
    print(json.dumps({"medianPairedSpeedup": statistics.median(ratios), "aggregateSpeedup": speedup,
                      "allEvidencePresent": passed, "aggregateTargetMet": passed and met}))
    if not passed:
        return 1
    return 0 if met else 2


if __name__ == "__main__":
    sys.exit(main())
