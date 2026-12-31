"""Inspect a real Product run, its child executions and the committed handoff on its worker."""
import argparse
import json
from hashlib import sha256
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "workers"), str(ROOT / "console")]
from common import product, product_v2  # noqa: E402
from common.conductor_config import api  # noqa: E402


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def tasks(workflow):
    for task in workflow["tasks"]:
        yield task
        if task["taskType"] == "SUB_WORKFLOW" and task.get("subWorkflowId"):
            yield from tasks(api("GET", "/workflow/" + task["subWorkflowId"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("--expect", choices=["research", "checklist", "review", "api", "disclosure"], required=True)
    args = parser.parse_args()
    wf = api("GET", "/workflow/" + args.run)
    out = wf["output"]
    expected = "REVIEWED" if args.expect == "review" else "DELIVERED"
    require(wf["status"] == "COMPLETED" and out.get("delivered") and out.get("verdict") == expected,
            f"{wf['status']} {out.get('verdict')}, expected {expected}")
    handoff = out["sourceHandoff"]
    repo = handoff["sourceRepoPath"]
    head = out["head"]
    require(handoff["commit"] == head, "Handoff points to a different revision")

    def read(path):
        return subprocess.check_output(["git", "-C", repo, "show", head + ":" + path])

    agents = [t for t in tasks(wf) if t["taskType"] == "coding_agent" and t["status"] == "COMPLETED"]
    routes = [(t["outputData"].get("execution") or {}).get("productRoute") for t in agents]
    print(args.run, head, out["verdict"], (wf["endTime"] - wf["startTime"]) / 1000, "seconds", routes)
    require(read(product.REPORT_MD), "Empty handoff")
    definition = api("GET", "/metadata/workflow/product?version=1")
    require("productV2" not in definition["inputParameters"] and "productV2" not in definition["inputTemplate"],
            "Product still exposes a legacy switch")
    require(all(routes) and "product_plan" in routes and "product_evaluate" in routes,
            "A Product task bypassed the evidence workflow")
    require(out["productV2"] and out["mode"] in product_v2.MODES, "Missing v2 classification")
    evidence = json.loads(read(product_v2.EVIDENCE))
    latest = {a["item"]: a for a in evidence["assignments"]}
    require(latest and all(a["accepted"] and not a["gaps"] for a in latest.values()), "Unresolved evidence")
    require(routes.count("product_challenge") >= len(latest), "Missing independent review")
    for a in latest.values():
        require(read(f"product/research/{a['item']}/round-{a['round']}.md"), "Missing report")
    if args.expect == "review":
        require(read(product.REVIEW_MD) and "repository" in routes, "Missing repository review")
        benchmarks = [a for a in latest.values() if a["execution"] == "benchmark"]
        require(benchmarks, "No benchmark assignment")
        for a in benchmarks:
            script = product_v2.benchmark_script(a["item"], a["round"])
            require(read(script).strip(), "No reproducible benchmark script")
            fingerprint = sha256(("python3 " + script).encode()).hexdigest()
            require(a["commands"] == [fingerprint], "Receipt does not match the assigned benchmark")
        return
    from console import app
    for path in (product.BRIEF, product.BAR, product.DECISIONS, product_v2.TODO):
        require(read(path).strip(), path)
    journeys = {j["id"] for j in json.loads(read(product.JOURNEYS_JSON))}
    steps = json.loads(read(product.ROADMAP_JSON))
    require(steps and all(s["journeys"] and set(s["journeys"]) <= journeys for s in steps), "Invalid roadmap")
    require(steps[0]["title"] in app.product_build_request(args.run), "Build did not receive step one")
    if args.expect == "api":
        require("reason" in routes and "GET /status" in read(product.BRIEF).decode(), "Missing status API contract")
    if args.expect == "research":
        web = [t for t, route in zip(agents, routes) if route == "research"]
        require(any(a["startTime"] < b["endTime"] and b["startTime"] < a["endTime"]
                    for a in web for b in web if a is not b), "Searches did not overlap")
        sources = {url.split("#")[0] for a in latest.values() if a["execution"] == "research" for url in a["sources"]}
        require(sources and all(evidence["sources"][url]["observations"] for url in sources),
                "Missing provider grounding")
    if args.expect in ("checklist", "disclosure"):
        browser = next(a["browser"] for a in latest.values() if a["execution"] == "browser")
        require({s["width"] for s in browser["observations"]} == {390, 1440}, "Missing viewport")
        for s in browser["observations"]:
            require(not s["overflow"] and not s["unlabeled"] and not s.get("defects"), "Layout failed")
            if args.expect == "checklist":
                require(s["keyboardToggle"] and s["pointerRestore"], "Checkbox interaction failed")
            else:
                require(s.get("disclosures") and s.get("expanded"), "Disclosure never opened")
                require("defects" in s, "Missing element geometry inspection")
                require(any(path.endswith(f"-{s['width']}.expanded.png") for path in browser["images"]),
                        "Missing expanded capture")
            base = product.SCREENS + "/" + Path(s["screen"]).stem
            require(read(base + ".png") and json.loads(read(base + ".contract.json"))["elements"], base)
        if args.expect == "disclosure":
            prepare = next(t for t in wf["tasks"] if t["referenceTaskName"] == "prepare")
            prototypes = [a for a in prepare["outputData"]["items"] if a["execution"] == "prototype"]
            require(prototypes and all(a.get("blueprints") for a in prototypes), "No blueprint selected")
            require(b'data-theme="' in read(base + ".html"), "No explicit theme mode")
        for path in browser["images"]:
            require(read(path).startswith(b"\x89PNG"), "Missing screenshot")


if __name__ == "__main__":
    main()
