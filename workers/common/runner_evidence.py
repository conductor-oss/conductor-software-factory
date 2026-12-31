"""Normalize runner reports before console output is shortened.

Only a failed comparison from the test phase may trigger implementation work.
A command check (for example a compiler or smoke script) can still define
success by its exit status. Runner summaries take precedence over that default.
"""
import ast
from pathlib import Path
import re
import shlex
import shutil
import sys


def judge(binding, phase, ran, comparison, code):
    if binding != "current" or phase != "body" or ran is not True:
        return "recover"
    if comparison == "equal" and code == 0:
        return "pass"
    if comparison == "different" and code == 1:
        return "defect"
    return "recover"


def report(output, code):
    text = re.sub(r"\x1b\[[0-9;]*m", "", output)
    # Read all suites. An earlier setup failure cannot be hidden by a later pass.
    if re.search(r"(?im)^(?:ERROR (?:at (?:setup|teardown) of |collecting )|ERROR: (?:setUp|tearDown)"
                 r"|[ \t]*File .+, line \d+, in (?:setUp|tearDown)(?:Class|Module)?\s*$"
                 r"|.*failureType:\s*['\"]?(?:hookFailed|cancelledByParent)"
                 r"|.*\b(?:beforeAll|afterAll|beforeEach|afterEach) hook failed\b)", text):
        return {"phase": "setup", "ran": False, "comparison": "unknown"}
    if re.search(r"(?im)^(?:Ran 0 tests?\b|NO TESTS RAN\b|no tests (?:ran|found|collected)\b|collected 0 items\b"
                 r"|.*\bno checks executed\b|1\.\.0\b|# tests 0$|.*\[no tests to run\]|Tests run: 0,)"
                 r"|^# (?:skipped|todo|cancelled) [1-9]\d*$|^ok \d+ .*# (?:SKIP|TODO)\b"
                 r"|^(?:OK|FAILED) \(.*(?:skipped|errors)=[1-9]"
                 r"|^(?:=+\s*)?(?:\d+ (?:passed|failed), )*\d+ skipped(?:,| in )"
                 r"|^\s*Tests\s+.*[1-9]\d* (?:skipped|todo)\b", text):
        return {"phase": "discovery", "ran": False, "comparison": "skip"}
    # Positive evidence from case failures. Generic TAP 'not ok' and a mention
    # of an exception anywhere in arbitrary text are not case observations.
    cases = []
    if re.search(r"(?m)^Ran [1-9]\d* tests? in .+\n\s*FAILED \(failures=[1-9]", text):
        cases.extend(re.findall(r"(?m)^FAIL: (test[^\n]+)", text))
    if re.search(r"(?m)^Expected:\n(?:[ \t].*\n)+Got:\n", text):
        cases.extend(re.findall(r"(?m)^Failed example:\n[ \t]+([^\n]+)", text))
    for pattern in (
        r"^FAILED ([^\s]+::[^\s]+)(?: - (?:assert |.*AssertionError)|$)",
        r"^--- FAIL: (\S+)",
        r"^test (\S+) \.\.\. FAILED$",
        r"^\s*×\s+(.+?)(?:\s+\d+ms)?$",
        r"^\s*FAIL\s+(\S+\s+> .+)$",
    ):
        cases.extend(re.findall(pattern, text, re.M))
    if re.search(r"(?m)^\s*(?:code:\s*['\"]?ERR_ASSERTION|name:\s*['\"]?AssertionError)", text):
        cases.extend(re.findall(r"(?m)^not ok \d+ - (.*)$", text))
    if code and (cases or re.search(r"(?m)^Traceback \(most recent call last\):[\s\S]*?^AssertionError(?::|$)"
                                    r"|^\s*(?:java\.lang\.|org\.opentest4j\.)Assertion(?:Failed)?Error:"
                                    r"|^AssertionError \[ERR_ASSERTION\]|^Failures: [1-9]", text)):
        return {"phase": "body", "ran": True, "comparison": "different", "cases": sorted(set(cases))}
    return {}


def probes(work, rows):
    """Resolve concrete missing resources by observation only. Never evaluate project input."""
    found = {}
    for row in rows:
        if row.get("outcome") not in ("DEPENDENCY_BLOCKED", "INFRA_FAILURE"):
            continue
        output = str(row.get("output") or "")
        module = re.search(r"No module named ['\"]([A-Za-z_][\w.]*)['\"]", output)
        tool = re.search(r"(?:^|[\s:])([\w.+-]+): (?:command )?not found\b", output)
        if module:
            roots = [str(Path(work).resolve()), *[p for p in sys.path if p and Path(p).is_absolute()]]
            # Static path declarations in standalone scripts are common for local
            # packages. A probe may inspect presence only and cannot import code.
            try:
                script = (Path(work) / shlex.split(row["command"])[1]).resolve()
                if script.is_relative_to(Path(work).resolve()) and script.suffix == ".py" and script.stat().st_size < 524288:
                    for node in ast.walk(ast.parse(script.read_bytes())):
                        if (isinstance(node, ast.Call) and node.args
                                and ast.unparse(node.func) in ("sys.path.insert", "sys.path.append")
                                and isinstance(node.args[-1], ast.Constant)):
                            path = node.args[-1].value
                            if isinstance(path, str) and Path(path).is_absolute():
                                roots.append(path)
            except (IndexError, KeyError, OSError, SyntaxError, ValueError):
                pass
            paths = [Path(p).joinpath(*module[1].split(".")) for p in roots]
            found[row["id"]] = {"files": [str(f) for p in paths for f in (p.with_suffix(".py"), p / "__init__.py")]}
        elif tool and tool[1] not in (".", ".."):
            found[row["id"]] = {"tool": tool[1], "files": [str(Path(work, "node_modules", ".bin", tool[1]))]}
    return found


def ready(probes):
    return sorted(k for k, v in probes.items() if (v.get("tool") and shutil.which(v["tool"]))
                  or any(Path(f).is_file() for f in v["files"]))
