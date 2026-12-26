"""Exercise a real Gradle module in a disposable checkout with a populated .cc-cache/gradle.

PYTHONPATH=workers workers/.venv/bin/python scripts/prove_gradle_sandbox.py TREE native-examples 98
"""
import argparse
from pathlib import Path
import subprocess
import time
import xml.etree.ElementTree as ET

from common import check_execution, coding_agent, sandbox_doctor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path)
    parser.add_argument("module")
    parser.add_argument("expected", type=int)
    args = parser.parse_args()
    tree = args.tree.resolve()
    reports = tree / args.module / "build/test-results/test"
    env = check_execution.inherited_environment(coding_agent._tool_cache_env(str(tree), sandbox=True))
    task = ":" + args.module.replace("/", ":") + ":test"
    start = time.time_ns()
    subprocess.run([sandbox_doctor.codex_bin(), "sandbox", "-c", 'sandbox_mode="workspace-write"',
                    "-c", "sandbox_workspace_write.network_access=true", "--", "./gradlew", "--offline", "--no-daemon", "--rerun-tasks", "-q", task],
                   cwd=tree, env=env, check=True)
    suites = [ET.parse(p).getroot() for p in reports.glob("TEST-*.xml") if p.stat().st_mtime_ns >= start]
    totals = [sum(int(s.get(field, 0)) for s in suites) for field in ("tests", "failures", "errors", "skipped")]
    print("Tests, failures, errors, skipped", totals)
    if not suites or totals != [args.expected, 0, 0, 0]:
        raise SystemExit("Expected a fresh complete pass")


if __name__ == "__main__":
    main()
