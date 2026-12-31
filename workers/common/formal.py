"""Formal specs: prove the design with TLC, and turn the bounded model into a transition-covering trace
suite the conformance runner replays against the program (docs/FORMAL_SPEC_DESIGN.md).

The architect writes, in ``.cc/spec/`` (the harness's own folder: the spec is the coding factory's
working material, not a file the project's people need):

- ``<Module>.tla`` and ``<Module>.cfg`` — the spec and its bounds (CONSTANTS, INIT, NEXT, INVARIANTs);
- ``abstraction.json`` — ``{"module", "config", "state": [variables compared after each step],
  "result": variable holding the last action's observable result, "adapter": the command that runs the
  adapter, "mutants": [{"invariant", "next"}]}`` where each mutant ``next`` is an alternative NEXT operator
  in the spec with a fault that must break ``invariant``.

``prove(workdir)`` model-checks the spec, checks every mutant is caught, dumps the state graph and writes
``.cc/conformance/traces.json``. Results are cached by the hash of ``.cc/spec/`` so a measurement of
an unchanged spec costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import deque

from common import csf_home

SPEC_DIR = os.path.join(".cc", "spec")
LEGACY_SPEC_DIR = os.path.join("design", "spec")  # where runs before 2026-11-14 wrote it
OUT_DIR = os.path.join(".cc", "conformance")
TLA_HOME = os.environ.get("CONDUCTOR_TLA_HOME") or csf_home.cache("tla")
TLA_JAR = os.path.join(TLA_HOME, "tla2tools.jar")
TLA_URL = "https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar"
MAX_TRANSITIONS = 20000  # beyond this the bounds are too big to replay: the architect is asked to shrink them
MAX_WALK_STEPS = 400  # one trace of the suite (``traces``): a divergence ends only its own walk
# The trace suite's form: part of the proof's hash, so a proof made before a change of form is made again.
SUITE_FORM = "walks-1"


# ─────────────────────────────── TLC ───────────────────────────────
def ensure_tlc() -> str:
    """The TLA+ tools jar (the official release), installed once per host in the harness cache."""
    if os.path.isfile(TLA_JAR) and os.path.getsize(TLA_JAR) > 1_000_000:
        return TLA_JAR
    os.makedirs(TLA_HOME, exist_ok=True)
    tmp = TLA_JAR + ".part"
    from common.exec import run
    run(["curl", "-sSfL", "-o", tmp, TLA_URL])
    os.replace(tmp, TLA_JAR)
    return TLA_JAR


def _tlc(spec_dir: str, module: str, cfg_text: str, *, dump: str = "") -> dict:
    """Run TLC on ``module`` with the given config text, in a scratch copy of the spec folder."""
    from common import check_execution
    jar = ensure_tlc()
    with tempfile.TemporaryDirectory(prefix="tlc-") as tmp:
        for name in os.listdir(spec_dir):
            if name.endswith(".tla"):
                shutil.copy(os.path.join(spec_dir, name), tmp)
        with open(os.path.join(tmp, "Run.cfg"), "w", encoding="utf-8") as fh:
            fh.write(cfg_text)
        argv = ["java", "-XX:+UseParallelGC", "-cp", jar, "tlc2.TLC", "-workers", "auto", "-cleanup",
                "-config", "Run.cfg"]
        graph_path = os.path.join(tmp, "graph.dot")
        if dump:
            argv += ["-dump", "dot,actionlabels", graph_path]
        argv.append(module)
        # The graph is held to the transitions the harness can replay while TLC writes it: checked only after it was
        # read whole, a model whose bounds were too big ran TLC to a graph so large that parsing it held the release
        # step at 35 GB for hours, retried each time the server gave up on it (run R268, design-spec).
        counted = _EdgeCounter(graph_path) if dump else None
        r = check_execution.execute(argv, cwd=tmp, env=check_execution.inherited_environment(), stall_after_s=300,
                                    stop_if=counted.over if counted else None)
        out = (r.stdout or "") + (r.stderr or "")
        graph = ""
        if r.limited:
            return {"exitCode": r.exit_code, "output": out, "graph": "", "violated": "", "error": "",
                    "tooLarge": counted.edges if counted else 0, "generated": 0, "distinct": 0}
        if dump and os.path.isfile(graph_path):
            with open(os.path.join(tmp, "graph.dot"), encoding="utf-8") as fh:
                graph = fh.read()
    m = re.search(r"(\d+) states generated, (\d+) distinct states found", out)
    return {"exitCode": r.exit_code, "output": out, "graph": graph,
            "violated": _violated(out), "error": _error(out, r.exit_code),
            "generated": int(m.group(1)) if m else 0, "distinct": int(m.group(2)) if m else 0}


class _EdgeCounter:
    """How many transitions TLC has written to its graph so far, read from where the last look stopped."""

    def __init__(self, path: str):
        self.path, self.offset, self.edges, self.tail = path, 0, 0, b""

    def over(self) -> str:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.offset)
                chunk = fh.read()
        except OSError:
            return ""
        self.offset += len(chunk)
        data = self.tail + chunk
        self.edges += data.count(b" -> ")
        self.tail = data[-3:]  # shorter than " -> ": a match split across two reads is counted once, with the next
        if self.edges > MAX_TRANSITIONS:
            return f"the state graph passed {MAX_TRANSITIONS} transitions: the model's bounds are too large to replay"
        return ""


def _violated(out: str) -> str:
    m = re.search(r"Error: Invariant (\w+) is violated", out)
    return m.group(1) if m else ""


def _error(out: str, code: int) -> str:
    if code == 0 or _violated(out):
        return ""
    lines = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith(("TLC2", "Running", "Parsing", "Semantic", "Starting", "Implied", "Computing", "Checking", "Finished", "The depth", "The average"))]
    return "\n".join(lines[-25:])


def _counterexample(out: str) -> str:
    """TLC's error trace, trimmed for a prompt."""
    i = out.find("Error:")
    return out[i:i + 4000] if i >= 0 else out[-2000:]


# ─────────────────────────────── TLA+ values → JSON ───────────────────────────────
class _Parser:
    """TLA+ values as TLC prints them: strings, numbers, booleans, model values, ``<<…>>`` sequences,
    ``{…}`` sets, ``[k |-> v]`` records/functions, ``(k :> v @@ …)`` functions. A set becomes
    ``{"$set": [...]}`` so the comparison can treat it as unordered."""

    def __init__(self, text: str):
        self.s, self.i = text, 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n":
            self.i += 1

    def peek(self, tok: str) -> bool:
        self.ws()
        return self.s.startswith(tok, self.i)

    def eat(self, tok: str):
        self.ws()
        if not self.s.startswith(tok, self.i):
            raise ValueError(f"expected {tok!r} at {self.i}: {self.s[self.i:self.i + 40]!r}")
        self.i += len(tok)

    def value(self):
        self.ws()
        c = self.s[self.i] if self.i < len(self.s) else ""
        if c == '"':
            return self.string()
        if self.s.startswith("<<", self.i):
            return self.seq()
        if c == "{":
            return self.set()
        if c == "[":
            return self.record()
        if c == "(":
            return self.func()
        m = re.compile(r"-?\d+").match(self.s, self.i)
        if m:
            self.i = m.end()
            return int(m.group())
        m = re.compile(r"[A-Za-z_][A-Za-z0-9_]*").match(self.s, self.i)
        if m:
            self.i = m.end()
            return {"TRUE": True, "FALSE": False}.get(m.group(), m.group())
        raise ValueError(f"unexpected {self.s[self.i:self.i + 40]!r}")

    def string(self):
        self.eat('"')
        out = []
        while self.s[self.i] != '"':
            if self.s[self.i] == "\\":
                self.i += 1
                out.append({"n": "\n", "t": "\t"}.get(self.s[self.i], self.s[self.i]))
            else:
                out.append(self.s[self.i])
            self.i += 1
        self.i += 1
        return "".join(out)

    def items(self, close: str):
        out = []
        if self.peek(close):
            self.eat(close)
            return out
        while True:
            out.append(self.value())
            if self.peek(","):
                self.eat(",")
                continue
            self.eat(close)
            return out

    def seq(self):
        self.eat("<<")
        return self.items(">>")

    def set(self):
        self.eat("{")
        return {"$set": self.items("}")}

    def record(self):
        self.eat("[")
        out = {}
        while True:
            self.ws()
            m = re.compile(r'"?([^"|\s]+)"?\s*\|->').match(self.s, self.i)
            if not m:
                raise ValueError(f"record field expected at {self.s[self.i:self.i + 40]!r}")
            self.i = m.end()
            out[m.group(1)] = self.value()
            if self.peek(","):
                self.eat(",")
                continue
            self.eat("]")
            return out

    def func(self):
        self.eat("(")
        out = {}
        while True:
            k = self.value()
            self.eat(":>")
            out[_key(k)] = self.value()
            if self.peek("@@"):
                self.eat("@@")
                continue
            self.eat(")")
            return out


def _key(k) -> str:
    return k if isinstance(k, str) else json.dumps(k, sort_keys=True)


def parse_value(text: str):
    p = _Parser(text)
    v = p.value()
    p.ws()
    if p.i != len(p.s):
        raise ValueError(f"trailing text {p.s[p.i:p.i + 40]!r}")
    return v


def parse_state(label: str) -> dict:
    """A dot node label (``/\\ x = v\\n/\\ y = w``) as ``{x: v, y: w}``."""
    out = {}
    for part in re.split(r"(?:^|\n)/\\ ", label.replace("\\n", "\n")):
        part = part.strip()
        if not part:
            continue
        name, _, value = part.partition(" = ")
        out[name.strip()] = parse_value(value.strip())
    return out


# ─────────────────────────────── state graph → traces ───────────────────────────────
_NODE = re.compile(r'^(-?\d+) \[label="((?:[^"\\]|\\.)*)"(.*)\];?$')
_EDGE = re.compile(r'^(-?\d+) -> (-?\d+) \[label="((?:[^"\\]|\\.)*)"')


def _unescape(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def parse_graph(dot: str) -> tuple[dict, list, list]:
    """``(states, edges, initial)`` from TLC's ``-dump dot,actionlabels`` output."""
    states, edges, initial = {}, [], []
    for line in dot.splitlines():
        line = line.strip()
        e = _EDGE.match(line)
        if e:
            label = _unescape(e.group(3))
            name, _, rest = label.partition("(")
            args = parse_value("<<" + rest[:-1] + ">>") if rest else []
            edges.append((e.group(1), e.group(2), name.strip(), args))
            continue
        n = _NODE.match(line)
        if n:
            states[n.group(1)] = parse_state(_unescape(n.group(2)))
            if "style = filled" in n.group(3):
                initial.append(n.group(1))
    return states, edges, initial


def traces(states: dict, edges: list, initial: list) -> list[dict]:
    """A transition-covering suite of walks. Each trace is ``{"init": state, "steps": [{"action", "args",
    "state"}]}``, a path of the bounded model from an initial state; together they take every reachable transition at
    least once.

    One trace per transition, each the shortest path to it from a fresh reset, was 15,331 resets and 169,123 steps for a
    model of about 20,000 transitions, and replaying it took 55 minutes at every measurement (run R268). A walk
    takes an untaken transition from where it stands whenever there is one, and otherwise the shortest way to the
    nearest state that has one: the suite comes close to one step per transition and one reset per walk. A walk ends at
    ``MAX_WALK_STEPS`` so that one divergence, which ends its walk, leaves the rest of the model to the others."""
    out_edges: dict[str, list] = {}
    for src, dst, name, args in edges:
        out_edges.setdefault(src, []).append((dst, name, args))
    reach: set[str] = set(initial)
    q = deque(initial)
    while q:
        s = q.popleft()
        for dst, _name, _args in out_edges.get(s, []):
            if dst not in reach:
                reach.add(dst)
                q.append(dst)
    untaken: dict[str, list] = {}
    seen = set()
    for src, dst, name, args in edges:
        key = (src, dst, name, json.dumps(args, sort_keys=True))
        if src in reach and key not in seen:
            seen.add(key)
            untaken.setdefault(src, []).append((dst, name, args))
    left = sum(len(v) for v in untaken.values())

    def nearest(start: str) -> list | None:
        """The shortest path (``[(src, dst, name, args)]``) from ``start`` to a state with an untaken transition."""
        if untaken.get(start):
            return []
        back = {start: None}
        q = deque([start])
        while q:
            s = q.popleft()
            for dst, name, args in out_edges.get(s, []):
                if dst in back:
                    continue
                back[dst] = (s, name, args)
                if untaken.get(dst):
                    path, at = [], dst
                    while back[at] is not None:
                        src, n, a = back[at]
                        path.append((src, at, n, a))
                        at = src
                    return list(reversed(path))
                q.append(dst)
        return None

    suite = []
    while left:
        root = next((i for i in initial if nearest(i) is not None), None)
        if root is None:
            break
        at, steps = root, []
        while len(steps) < MAX_WALK_STEPS:
            path = nearest(at)
            if path is None:
                break
            for src, dst, name, args in path[:MAX_WALK_STEPS - len(steps)]:
                steps.append({"action": name, "args": args, "state": states[dst], "from": src})
                at = dst
            if len(steps) >= MAX_WALK_STEPS or not untaken.get(at):
                continue
            # Take the untaken transition that leads on to more untaken work, if one does.
            options = untaken[at]
            pick = max(range(len(options)), key=lambda k: (len(untaken.get(options[k][0]) or ()), -k))
            dst, name, args = options.pop(pick)
            if not options:
                del untaken[at]
            left -= 1
            steps.append({"action": name, "args": args, "state": states[dst], "from": at})
            at = dst
        if not steps:
            break
        suite.append({"init": states[root], "steps": steps})
    return suite


def shortest(states: dict, edges: list, initial: list) -> dict:
    """``{state id: [parent id, action, args]}``, the breadth-first tree of the bounded model (an initial state has
    ``None`` for its parent). A walk that diverges is explained by the shortest path to the transition it diverged on
    (common/conformance.py ``explain``): the first failing trace of a busy machine was two steps where one would do."""
    out_edges: dict[str, list] = {}
    for src, dst, name, args in edges:
        out_edges.setdefault(src, []).append((dst, name, args))
    tree: dict = {i: None for i in initial}
    q = deque(initial)
    while q:
        s = q.popleft()
        for dst, name, args in out_edges.get(s, []):
            if dst not in tree:
                tree[dst] = [s, name, args]
                q.append(dst)
    return tree


# ─────────────────────────────── the proof ───────────────────────────────
def spec_digest(workdir: str) -> str:
    """What the proof and the trace suite are a function of: the spec's files and the suite's form. The measurement
    names the spec's checks by it (swarm/tasks.py ``_spec_checks``)."""
    # R121: a carried proof bypasses prove() entirely. Invalidate both measurement commands
    # and replay checkpoints for graphs previously exported with permuted identities.
    spec_dir = os.path.join(workdir, SPEC_DIR)
    form = SUITE_FORM + ("-concrete-ids" if _symmetric(spec_dir) else "")
    return hashlib.sha256((_hash(spec_dir) + form).encode()).hexdigest()


def _hash(spec_dir: str) -> str:
    h = hashlib.sha256()
    for name in sorted(os.listdir(spec_dir)):
        p = os.path.join(spec_dir, name)
        if os.path.isfile(p):
            h.update(name.encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def _symmetric(spec_dir: str) -> bool:
    """Whether a config of the spec declares SYMMETRY."""
    for name in os.listdir(spec_dir) if os.path.isdir(spec_dir) else []:
        if name.endswith(".cfg"):
            try:
                with open(os.path.join(spec_dir, name), encoding="utf-8") as fh:
                    if any(ln.strip().startswith("SYMMETRY") for ln in fh):
                        return True
            except OSError:
                continue
    return False


def _cfg_without(cfg: str, keyword: str) -> str:
    """The config with every ``keyword`` line (and its indented continuation) removed."""
    out, skip = [], False
    for ln in cfg.splitlines():
        head = ln.strip().split()[0] if ln.strip() else ""
        if head in ("CONSTANTS", "CONSTANT", "INIT", "NEXT", "SPECIFICATION", "INVARIANT", "INVARIANTS",
                    "PROPERTY", "PROPERTIES", "SYMMETRY", "VIEW", "CHECK_DEADLOCK", "ALIAS", "POSTCONDITION"):
            skip = head in (keyword, keyword + "S", keyword.rstrip("S"))
        if not skip:
            out.append(ln)
    return "\n".join(out) + "\n"


def examples(workdir: str, limit: int = 150) -> str:
    """The model's behaviour as short examples a reader can judge: for each action, the result it gives and the visible
    state after it, the shortest paths there from the start, up to three that take different actions on the way.
    A model that is wrong about the real thing passes the model checker; it was found only when the finished product was
    replayed against it (a Redis model kept a key after its expiry had passed, which Redis does not)."""
    try:
        with open(os.path.join(workdir, OUT_DIR, "traces.json"), encoding="utf-8") as fh:
            suite = json.load(fh)
    except (OSError, ValueError):
        return ""
    visible, result = list(suite.get("state") or []), str(suite.get("result") or "")
    best: dict = {}
    for trace in suite.get("traces") or []:
        steps = trace.get("steps") or []
        for n, step in enumerate(steps):
            state = step.get("state") or {}
            key = (step.get("action"), json.dumps(state.get(result), sort_keys=True),
                   json.dumps({v: state.get(v) for v in visible}, sort_keys=True))
            ways = best.setdefault(key, {})
            on_the_way = frozenset(s.get("action") for s in steps[:n])
            if on_the_way not in ways or n + 1 < len(ways[on_the_way]):
                ways[on_the_way] = steps[:n + 1]

    def short(v):
        return json.dumps(v, sort_keys=True, separators=(",", ":"))

    lines = []
    for path in sorted((p for ways in best.values() for p in sorted(ways.values(), key=len)[:3]), key=len)[:limit]:
        said = "; ".join(f"{s.get('action')}({', '.join(map(str, s.get('args') or []))})"
                         + (f" → {short((s.get('state') or {}).get(result))}" if result else "") for s in path)
        after = (path[-1].get("state") or {})
        lines.append(f"- {said}. Then {', '.join(f'{v} = {short(after.get(v))}' for v in visible)}")
    return "\n".join(lines)


def prove(workdir: str) -> dict:
    """Model-check the spec, check its mutants, and write the trace suite. ``{"ok", "summary",
    "feedback", "traces", "transitions", "states", ...}``; ``ok`` is False with ``feedback`` (what to fix,
    with TLC's counterexample) when the spec does not hold, a mutant is not caught, or it is too large."""
    spec_dir = os.path.join(workdir, SPEC_DIR)
    abstraction_path = os.path.join(spec_dir, "abstraction.json")
    if not os.path.isfile(abstraction_path):
        return {"ok": False, "missing": True, "summary": "no formal spec",
                "feedback": f"No formal spec: write {SPEC_DIR}/abstraction.json, the .tla module and its .cfg."}
    out_dir = os.path.join(workdir, OUT_DIR)
    os.makedirs(out_dir, exist_ok=True)
    digest = spec_digest(workdir)
    proof_path = os.path.join(out_dir, "proof.json")
    try:
        with open(proof_path, encoding="utf-8") as fh:
            cached = json.load(fh)
        if cached.get("specHash") == digest:
            return {**cached, "cached": True}
    except (OSError, ValueError):
        pass
    try:
        with open(abstraction_path, encoding="utf-8") as fh:
            abstraction = json.load(fh)
        module = str(abstraction["module"])
        with open(os.path.join(spec_dir, str(abstraction.get("config") or f"{module}.cfg")), encoding="utf-8") as fh:
            cfg = fh.read()
    except (OSError, ValueError, KeyError) as e:
        return {"ok": False, "summary": "unreadable spec", "feedback": f"The formal spec could not be read: {e}"}

    result = {"specHash": digest, "module": module, "symmetric": False}
    # The graph is the trace suite, so it is taken without SYMMETRY. Under symmetry TLC keeps one state for each set of
    # permuted ones, and a step's successor is that representative: the step names one id and the state shows another
    # changed. Run R121's lead added `SYMMETRY Permutations(Ids)` to stay under the transition limit, and 203 steps
    # in 178 of its 3,690 traces moved the employee the action did not name (OffboardCancel(e2) reactivated e1): the
    # replay of a correct program diverged in every measurement (2026-12-21). The invariants hold the same without it.
    main = _tlc(spec_dir, module, _cfg_without(cfg, "SYMMETRY"), dump="graph")
    result.update(states=main["distinct"], generated=main["generated"])
    if main.get("tooLarge"):
        return {**result, "ok": False, "summary": f"more than {MAX_TRANSITIONS} transitions: bounds too large",
                "feedback": f"The bounded model has more than {MAX_TRANSITIONS} transitions (TLC was stopped at "
                            f"{main['tooLarge']}); shrink the constants in the .cfg (fewer ids and values) so every "
                            f"transition can be replayed. SYMMETRY does not shrink it: the replayed graph is taken "
                            f"without it."}
    if main["error"]:
        return {**result, "ok": False, "summary": "TLC could not check the spec",
                "feedback": f"TLC could not check {module}:\n{main['error']}"}
    if main["violated"]:
        return {**result, "ok": False, "summary": f"invariant {main['violated']} is violated",
                "feedback": f"The spec violates its invariant {main['violated']}. TLC's counterexample:\n"
                            + _counterexample(main["output"])}
    states, edges, initial = parse_graph(main["graph"])
    if len(edges) > MAX_TRANSITIONS:
        return {**result, "ok": False, "summary": f"{len(edges)} transitions: bounds too large",
                "feedback": f"The bounded model has {len(edges)} transitions (limit {MAX_TRANSITIONS}); shrink the "
                            f"constants in the .cfg (fewer ids and values) so every transition can be replayed. SYMMETRY does "
                            f"not shrink it: the replayed graph is taken without it."}
    # Each invariant must be able to fail: its mutant NEXT must be caught.
    mutants = []
    for m in abstraction.get("mutants") or []:
        inv, nxt = str(m.get("invariant") or ""), str(m.get("next") or "")
        mcfg = _cfg_without(_cfg_without(cfg, "NEXT"), "INVARIANT") + f"NEXT {nxt}\nINVARIANT {inv}\n"
        r = _tlc(spec_dir, module, mcfg)
        mutants.append({"invariant": inv, "next": nxt, "caught": r["violated"] == inv,
                        "error": r["error"][:500]})
    uncaught = [m for m in mutants if not m["caught"]]
    suite = traces(states, edges, initial)
    with open(os.path.join(out_dir, "traces.json"), "w", encoding="utf-8") as fh:
        json.dump({"module": module, "state": abstraction.get("state") or [], "result": abstraction.get("result") or "",
                   "adapter": abstraction.get("adapter") or "", "traces": suite,
                   # The way to explain a divergence in the fewest steps: the model's shortest paths and its states.
                   "shortest": shortest(states, edges, initial),
                   "states": {k: v for k, v in states.items()}}, fh)
    result.update(transitions=len(edges), traces=len(suite), mutants=mutants,
                  steps=sum(len(t["steps"]) for t in suite))
    invariants = re.findall(r"^\s*INVARIANTS?\s+(.+)$", cfg, re.M)
    if uncaught:
        result.update(ok=False, summary=f"{len(uncaught)} mutant(s) not caught",
                      feedback="These faults should break their invariant but TLC accepts them, so the invariant "
                               "cannot fail (vacuous) or the mutant is not a fault: "
                               + "; ".join(f"{m['next']} vs {m['invariant']}" + (f" ({m['error']})" if m["error"] else "")
                                           for m in uncaught))
    else:
        result.update(ok=True, summary=(f"invariants {', '.join(invariants) or '(none)'} hold in all {main['distinct']} "
                                        f"states; {len(mutants)} mutant(s) caught; {len(suite)} traces cover all "
                                        f"{len(edges)} transitions"), feedback="")
    with open(proof_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    return result
