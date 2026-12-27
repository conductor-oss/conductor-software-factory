"""Fail CI for unbounded startup loops or literal test binds in shipped helpers."""

from pathlib import Path
import re

root = Path(__file__).resolve().parents[1]
violations = []
files = set()
for folder in ("workers/common", "workers/defaults/checks", "app-templates", "scripts"):
    for path in (root / folder).rglob("*"):
        if path.suffix not in {".py", ".mjs", ".sh"} or path.name == "audit_ports.py":
            continue
        if "app-templates" in path.parts and path.suffix != ".sh":
            continue
        files.add(path)
        lines = path.read_text().splitlines()
        for i, line in enumerate(lines):
            if line.strip().startswith(("#", "//")):
                continue
            if re.search(
                r"\.listen\(\s*[1-9]\d{1,4}\b|\.bind\(\(\s*['\"](?:localhost|127\.0\.0\.1)['\"],\s*[1-9]\d+", line
            ):
                violations.append((path, i, "fixed host port"))
            if re.search(
                r"^\s*(while|until) .*(_answers|_listening|_pid_alive|pg_isready|curl |docker exec)", line
            ):
                if not re.search("deadline|startup_ticks|monotonic", "\n".join(lines[max(0, i - 4) : i + 6])):
                    violations.append((path, i, "unbounded startup loop"))
for path, line, why in violations:
    print(f"{path.relative_to(root)}:{line + 1} {why}")
print(len(files), "files audited,", len(violations), "violations")
raise SystemExit(bool(violations))
