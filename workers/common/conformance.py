"""Replay the spec's trace suite against the program through its adapter (docs/FORMAL_SPEC_DESIGN.md).

The adapter is a long-running program speaking JSON lines on stdin/stdout:

    {"op": "reset"}                                    -> {"ok": true}
    {"op": "step", "action": "Create", "args": [...]}  -> {"ok": true, "result": <observable result>}
    {"op": "state"}                                    -> {"ok": true, "state": {<spec variable>: <value>}}

After every step the program's result must equal the spec's ``result`` variable and its abstract state
must equal the spec's ``state`` variables. Every trace is the shortest path to one transition of the
bounded model, so a mismatch is reported with the shortest explanation there is.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time

MAX_REPORTED = 8
# A replay stops once this many traces have diverged: the first ones are what the architect fixes, and a program that
# diverges everywhere once replayed every remaining trace only to say the same thing again.
MAX_DIVERGING = 3 * MAX_REPORTED


def _order(v):
    return json.dumps(v, sort_keys=True, default=str)


def _is_set(v) -> bool:
    return isinstance(v, dict) and set(v) == {"$set"}


def canon(v):
    """A spec value in comparable form: a set becomes a sorted list (sets are unordered)."""
    if _is_set(v):
        return sorted((canon(x) for x in v["$set"]), key=_order)
    if isinstance(v, dict):
        return {k: canon(x) for k, x in v.items()}
    if isinstance(v, list):
        return [canon(x) for x in v]
    return v


def shape(expected, actual):
    """The program's value in comparable form, shaped by the spec's: where the spec has a set, the
    program's list is compared unordered; an empty TLA+ function (printed ``<<>>``) equals ``{}``."""
    if canon(expected) in ([], {}) and actual in ([], {}, None):
        return canon(expected)
    if _is_set(expected) and isinstance(actual, list):
        template = expected["$set"][0] if expected["$set"] else None
        return sorted((shape(template, a) for a in actual), key=_order)
    if isinstance(expected, dict) and not _is_set(expected) and isinstance(actual, dict):
        return {k: shape(expected.get(k), v) for k, v in actual.items()}
    if isinstance(expected, list) and isinstance(actual, list):
        return [shape(expected[i] if i < len(expected) else (expected[0] if expected else None), a)
                for i, a in enumerate(actual)]
    return actual


def normalize(expected, actual) -> tuple:
    return canon(expected), shape(expected, actual)


class Adapter:
    """The adapter process, one request at a time."""

    def __init__(self, command: str, cwd: str, env: dict, *, should_stop=None):
        # A long-running, interactive process (one JSON line in, one out, for every step of every trace),
        # so a Popen with the shared runtime environment rather than a one-shot command.
        from common import check_execution
        self.marker = check_execution.new_launch_marker()
        launch = check_execution.inherited_environment(env)
        launch[check_execution.LAUNCH_MARKER] = self.marker
        from common import launch_guard
        self.guard = launch_guard.Guard(self.marker)
        try:
            self.guard.configure(launch)
            self.proc = subprocess.Popen(shlex.split(command), cwd=cwd, env=launch,
                                         stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                         start_new_session=True)
            self.seen = 0
            self.finished, self.stalled = threading.Event(), threading.Event()
            self.reason = check_execution.watch_process(self.proc, self.marker, [self], should_stop, 300,
                                                        self.stalled, self.finished)
            self.stderr: list[str] = []
            threading.Thread(target=self._drain, daemon=True).start()
        except BaseException:
            self.guard.close()
            raise

    def _drain(self):
        for line in self.proc.stderr:
            self.seen += len(line)
            self.stderr.append(line)
            del self.stderr[:-200]

    def call(self, msg: dict) -> dict:
        if self.proc.poll() is not None:
            raise RuntimeError(f"the adapter exited (code {self.proc.returncode}): {''.join(self.stderr)[-1500:]}")
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        self.seen += len(line)
        if not line:
            raise RuntimeError(f"the adapter closed its output: {''.join(self.stderr)[-1500:]}")
        try:
            reply = json.loads(line)
            if not isinstance(reply, dict) or type(reply.get("ok")) is not bool:
                raise RuntimeError("adapter response missing boolean ok: " + line[:300])
            return reply
        except ValueError:
            raise RuntimeError(f"the adapter answered something that is not JSON: {line[:300]!r}")

    def interruption(self):
        if self.stalled.is_set():
            return "adapter idle for 300 seconds"
        return self.reason[0] if self.reason else ""

    def close(self):
        from common import check_execution
        self.finished.set()
        try:
            self.proc.stdin.close()
            self.proc.wait(10)
        except Exception:  # noqa: BLE001 - it is going away either way
            pass
        try:
            if self.proc.poll() is None:
                check_execution._stop_group(self.proc, self.marker)
            else:
                check_execution.reap_marked(self.marker)
        finally:
            self.guard.close()


def obstruction(failure):
    """Classify failures to execute, separately from observable model mismatches."""
    if not failure:
        return ""
    if failure.get("fatal"):
        return "INFRA_FAILURE"
    if failure.get("expected") != "ok" or failure["what"] not in ("step", "state"):
        return ""
    from common import check_outcomes
    detail = str(failure.get("actual", ""))
    if re.search(r"\bspawnSync\b[^\n]*\bETIMEDOUT\b|\bsubprocess\.TimeoutExpired:", detail):
        return "timeout"
    outcome = check_outcomes.classify({"exitCode": 1, "output": detail})
    if outcome in ("DEPENDENCY_BLOCKED", "PERMISSION_BLOCKED", "INVALID_CHECK"):
        return outcome
    # The protocol uses ok=false when an operation could not be executed.
    # Only an observed result or state can establish a model divergence.
    # cf186a0a reran an entire package build after a failed command on each trace.
    return "UNRESOLVED"


def run(workdir: str, *, env: dict | None = None, should_stop=None, resume: str = "", progress=None,
        indices=None, checkpoint=None) -> dict:
    """Replay every trace of ``.cc/conformance/traces.json``. ``{"ok", "traces", "passed", "failed",
    "mismatches": [...], "summary", "seconds"}``. ``should_stop()`` giving a reason ends the replay even during a blocked read (the
    step it serves was ended from outside); so does the ``MAX_DIVERGING``-th diverging trace. With ``resume`` (what this
    replay is of: the tree and the spec), the traces a replay of the same thing already passed are not replayed again:
    a measurement that was ended and retried replayed its whole suite from the start (run R268, 25 minutes lost)."""
    path = os.path.join(workdir, ".cc", "conformance", "traces.json")
    try:
        with open(path, encoding="utf-8") as fh:
            suite = json.load(fh)
    except (OSError, ValueError) as e:
        return {"ok": False, "summary": f"no trace suite: {e}", "traces": 0, "passed": 0, "failed": 0, "mismatches": []}
    state_vars, result_var = list(suite.get("state") or []), str(suite.get("result") or "")
    command = str(suite.get("adapter") or "")
    if not command:
        return {"ok": False, "summary": "the spec names no adapter (abstraction.json \"adapter\")",
                "traces": 0, "passed": 0, "failed": 0, "mismatches": []}
    started = time.monotonic()
    adapter = Adapter(command, workdir, env or {}, should_stop=should_stop)
    passed, mismatches, seen, diverged, stopped = 0, [], set(), 0, ""
    progress_path = os.path.join(workdir, ".cc-cache", "conformance-progress.json")
    done: set = set()
    if resume:
        try:
            with open(progress_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            if saved.get("of") == resume:
                done = set(int(x) for x in saved.get("passed") or [])
        except (OSError, ValueError, TypeError):
            pass
    resumed = len(done)
    blocked = None
    total = len(suite.get("traces") or [])
    next_update = started

    def report_step(step):
        nonlocal next_update
        if progress and time.monotonic() >= next_update:
            progress({"progress": f"Trace {n + 1:,} of {total:,}, step {step} of {len(trace['steps'])}, "
                                  f"{len(done):,} passed, {diverged} diverged"})
            next_update = time.monotonic() + 10

    def save() -> None:
        if not resume:
            return
        try:
            os.makedirs(os.path.dirname(progress_path), exist_ok=True)
            with open(progress_path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump({"of": resume, "passed": sorted(done)}, fh)
            os.replace(progress_path + ".tmp", progress_path)
        except OSError:
            pass
    try:
        for n in (range(total) if indices is None else indices):
            trace = suite["traces"][n]
            if n in done:
                passed += 1
                continue
            why = should_stop() if should_stop else ""
            if why:
                stopped = str(why)
                break
            if diverged >= MAX_DIVERGING:
                stopped = f"{diverged} traces diverged; the rest were not replayed"
                break
            report_step(0)
            failure = _replay(adapter, trace, state_vars, result_var, report_step)
            if adapter.interruption():
                stopped = adapter.interruption()
                break
            if failure is None:
                if checkpoint and not checkpoint(n, None):
                    break
                passed += 1
                done.add(n)
                if len(done) % 50 == 0:
                    save()
                continue
            # A failed command cannot establish a model divergence. Replaying its
            # shortest path would repeat the command before other lanes can stop.
            if obstruction(failure):
                blocked = dict(failure, trace=n)
                if checkpoint:
                    checkpoint(n, failure)
                break
            failure = explain(adapter, suite, trace, failure, state_vars, result_var)
            if adapter.interruption():
                stopped = adapter.interruption()
                break
            if checkpoint and not checkpoint(n, failure):
                break
            diverged += 1
            key = (failure["action"], failure["what"])
            if key in seen:
                # The same divergence again: keep the shorter explanation of it.
                k = next(j for j, m in enumerate(mismatches) if (m["action"], m["what"]) == key)
                if len(failure.get("path") or []) < len(mismatches[k].get("path") or []):
                    mismatches[k] = {**failure, "trace": n}
            elif len(mismatches) < MAX_REPORTED:
                seen.add(key)
                mismatches.append({**failure, "trace": n})
            if failure.get("fatal"):
                break
    finally:
        adapter.close()
        save()
    # The shortest explanation first: a walk's order is not the order of its explanations' lengths.
    mismatches.sort(key=lambda m: (not m.get("fatal"), len(m.get("path") or []), m.get("trace", 0)))
    failed = total - passed
    unplayed = total - passed - diverged  # not replayed: the replay was stopped first
    summary = (f"{passed} of {total} traces conform (every transition of the bounded model)" if not failed else
               f"{diverged} of {total} traces diverge from the spec; first: " + _describe(mismatches[0]) if mismatches
               else f"{passed} of {total} traces conform, {unplayed} not replayed" if unplayed
               else f"{failed} of {total} traces diverge")
    if blocked:
        summary += f"; adapter blocked at trace {blocked['trace'] + 1}: " + _describe(blocked)
    if stopped:
        summary += f" (stopped: {stopped})"
    if resumed:
        summary += f" ({resumed} passed in an earlier replay of the same tree and spec, not replayed)"
    return {"obstruction": obstruction(blocked), "interrupted": bool(stopped and diverged < MAX_DIVERGING), "stalled": adapter.stalled.is_set(),
            "ok": failed == 0 and total > 0 and not stopped, "traces": total, "passed": passed, "failed": failed, "stopped": stopped,
            "mismatches": mismatches, "summary": summary, "seconds": round(time.monotonic() - started, 1)}


def _replay(adapter: Adapter, trace: dict, state_vars: list, result_var: str, report_step=None) -> dict | None:
    try:
        r = adapter.call({"op": "reset"})
        if not r.get("ok", False):
            return {"step": 0, "action": "reset", "what": "reset", "expected": "ok", "actual": r, "path": [], "fatal": True}
        path = []
        for i, step in enumerate(trace["steps"]):
            if report_step:
                report_step(i + 1)
            path.append(f"{step['action']}({', '.join(json.dumps(a) for a in step['args'])})")
            got = adapter.call({"op": "step", "action": step["action"], "args": step["args"]})
            # R121: PATCH failed and the adapter explained why, but "result null" hid
            # the correction from every reviewer. Preserve the error even for a state-only spec.
            if got.get("ok") is False:
                return {"step": i + 1, "action": step["action"], "what": "step", "expected": "ok",
                        "actual": got.get("error") or got, "path": path}
            if result_var:
                if "result" not in got or result_var not in step["state"]:
                    raise RuntimeError("missing required result for " + step["action"])
                exp, act = normalize(step["state"].get(result_var), got.get("result"))
                if exp != act:
                    return {"step": i + 1, "action": step["action"], "what": "result", "expected": exp, "actual": act, "path": path}
            if state_vars:
                reply = adapter.call({"op": "state"})
                if reply.get("ok") is False:
                    return {"step": i + 1, "action": step["action"], "what": "state", "expected": "ok",
                            "actual": reply.get("error") or reply, "path": path}
                st = reply.get("state")
                if not isinstance(st, dict):
                    raise RuntimeError("missing adapter state")
                for var in state_vars:
                    if var not in st or var not in step["state"]:
                        raise RuntimeError("missing required state field " + var)
                    exp, act = normalize(step["state"].get(var), st.get(var))
                    if exp != act:
                        return {"step": i + 1, "action": step["action"], "what": f"state {var}",
                                "expected": exp, "actual": act, "path": path}
        return None
    except (RuntimeError, BrokenPipeError) as e:
        return {"step": 0, "action": "adapter", "what": "adapter", "expected": "a running adapter", "actual": str(e),
                "path": [], "fatal": True}


def explain(adapter: "Adapter", suite: dict, trace: dict, failure: dict, state_vars: list, result_var: str) -> dict:
    """The shortest trace that diverges on the same transition as ``failure``: the model's shortest path to the state
    the walk stood in, then the transition. A walk covers many transitions on its way, so its own path to a divergence
    is rarely the shortest explanation; when the short trace conforms (the divergence needs the walk's history), the
    walk's is reported."""
    tree, states, step_no = suite.get("shortest") or {}, suite.get("states") or {}, int(failure.get("step") or 0)
    if failure.get("fatal") or step_no < 1 or not tree:
        return failure
    step = trace["steps"][step_no - 1]
    at, back = step.get("from"), []
    if at not in tree:
        return failure
    while tree.get(at) is not None:
        parent, name, args = tree[at]
        back.append({"action": name, "args": args, "state": states.get(at)})
        at = parent
    short = {"init": states.get(at), "steps": list(reversed(back)) + [{k: step[k] for k in ("action", "args", "state")}]}
    if len(short["steps"]) >= step_no:
        return failure
    again = _replay(adapter, short, state_vars, result_var)
    return again if (again and not obstruction(again) and
                     all(again[k] == failure[k] for k in ("action", "what", "expected", "actual"))) else failure


def _describe(m: dict) -> str:
    return (f"after {' → '.join(m['path']) or '(start)'}: {m['what']} expected {json.dumps(m['expected'])[:300]}, "
            f"the program gave {json.dumps(m['actual'])[:300]}")


def report(result: dict) -> str:
    """The conformance result as check output for the measurement and the architect."""
    lines = [result.get("summary") or ""]
    for m in result.get("mismatches") or []:
        lines.append("- " + _describe(m))
    return "\n".join(lines)
