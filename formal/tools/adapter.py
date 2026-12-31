"""Replay the worker's provisioning and session decisions over the TLC observations."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workers"))
from common import tools

for line in sys.stdin:
    msg = json.loads(line)
    if msg["op"] == "reset":
        phase, decision = "start", ""
        out = {"ok": True}
    elif msg["op"] == "step":
        name, args = msg["action"], msg["args"]
        if name == "Probe":
            phase, decision = "probed", tools.provision_action(*args[1:])
        elif name == "Restart":
            phase = "retry"
        elif name == "Finish":
            phase, decision = "done", tools.session_action(*args[1:])
        elif name != "Rest":
            raise ValueError(name)
        out = {"ok": True, "result": decision}
    else:
        out = {"ok": True, "state": {"phase": phase, "decision": decision}}
    print(json.dumps(out), flush=True)
