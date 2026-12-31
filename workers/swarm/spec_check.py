"""swarm_spec_check: check the spec the architect wrote, and return the requirements the build has to meet.

OpenSpec: the new and changed scenarios are the requirements. TLA+: the model checker runs the model, and one requirement
is added, that the product does what the model says. Without a spec the requirements pass through unchanged.
"""
import os
import re

from conductor.client.worker.worker_task import worker_task
from common import conformance, formal, git, openspec_spec
from common.results import fail, ok

PASSES = 3  # of the planning loop
GUIDE = os.path.join(formal.OUT_DIR, "README.md")
ADAPTER = os.path.join(formal.OUT_DIR, "adapter.mjs")
MODEL = f"The product does what the model in `{formal.SPEC_DIR}` says, in every one of its steps, as described in `{GUIDE}`."
ADAPTER_GUIDE = f"""# How to show that the product does what the model says

The model is in `{formal.SPEC_DIR}`. Its steps are replayed against the finished product through a small program,
`{ADAPTER}`. The component that puts the whole product together writes it. `abstraction.json` says under `mapping` how
each action is done through the product's public interface and how each part of the state is read back.

`{ADAPTER}` runs on Node and uses only its standard library. It reads one JSON line at a time and answers each with
exactly one JSON line. Nothing else goes to standard output, logs go to standard error.
- `{{"op":"reset"}}` is answered with `{{"ok":true}}`. All data of the product is empty again.
- `{{"op":"step","action":"<Action>","args":[...]}}` is answered with `{{"ok":true,"result":...}}`. It does the action on the
  running product and turns the product's answer into the value the model's result has.
- `{{"op":"state"}}` is answered with `{{"ok":true,"state":{{...}}}}`. It reads every variable listed under `state` back from the
  product, in the model's form: a function is an object, a set or a sequence is a list, a record is an object.

It starts the product itself on a free port and stops it when its input ends. It never answers from memory: every
result and every state comes from the running product. If the product is wrong, correct the product, not the adapter.

The replay is run for you after each session, and the shortest path to a difference is given back to you. Report this
statement with the file `{ADAPTER}`, the test `adapter` and the command `node --check {ADAPTER}`.
"""


def _scenarios(text):
    """Every scenario of a spec file by name: the requirement it belongs to, and what it says."""
    found, heading, rule, name = {}, "", [], None
    for line in text.splitlines():
        if m := re.match(r"###\s+Requirement:\s*(.+?)\s*$", line):
            heading, rule, name = m[1], [], None
        elif m := re.match(r"####\s+Scenario:\s*(.+?)\s*$", line):
            name = m[1]
            found[name] = (f"{heading}: {' '.join(rule)}", [])
        elif re.match(r"##?\s", line):
            heading, rule, name = "", [], None
        elif line.strip():
            (rule if name is None else found[name][1]).append(re.sub(r"^\s*[-*]\s+", "", line).replace("**", "").strip())
    return {name: (rule, " ".join(said)) for name, (rule, said) in found.items()}


def _openspec(work):
    """What is wrong with the spec, and its scenarios that the last commit does not have in the same words."""
    files = openspec_spec.spec_files(work)
    if not files:
        return [f"There is no OpenSpec spec in `{openspec_spec.SPECS}`. Write it."], ""
    lines, last = [], ""
    for path in files:
        with open(os.path.join(work, path), encoding="utf-8") as fh:
            now = _scenarios(fh.read())
        before = _scenarios(git.git(work, "show", f"HEAD:{path}", check=False).stdout)
        for name, (rule, said) in now.items():
            if before.get(name) != (rule, said):
                lines += [f"\n## {rule}"] if rule != last else []
                lines.append(f"- {name}: {said}")
                last = rule
    return openspec_spec.read(work)[1], "\n".join(lines)


def _tla(work):
    """What the model checker found, and the requirement that the product follows the model."""
    proof = formal.prove(work)
    os.makedirs(os.path.join(work, formal.OUT_DIR), exist_ok=True)
    with open(os.path.join(work, GUIDE), "w", encoding="utf-8") as fh:
        fh.write(ADAPTER_GUIDE)
    return [] if proof["ok"] else [proof["feedback"]], f"\n## The model\n- {MODEL}"


def check(work, specs, requirements):
    has = dict(openspec=bool(openspec_spec.spec_files(work)),
               tla=os.path.isfile(os.path.join(work, formal.SPEC_DIR, "abstraction.json")))
    kinds = [k for k in has if specs == k or specs == "auto" and has[k]]
    # With OpenSpec the scenarios are the requirements. An architect who also listed them had each one proven twice.
    problems, texts = [], [] if "openspec" in kinds else [requirements]
    for kind in kinds:
        found, text = (_openspec if kind == "openspec" else _tla)(work)
        problems += found
        texts.append(text)
    return dict(ok=not problems, kinds=kinds, problems="\n".join(f"- {p}" for p in problems), requirements="\n".join(filter(None, texts)))


def replay(work, env, stop_if):
    """Replay every step of the model against the finished product: whether it is the same, and if not, where."""
    result = conformance.run(work, env=env, should_stop=stop_if)
    return result["ok"], conformance.report(result)


@worker_task(task_definition_name="swarm_spec_check")
def swarm_spec_check(task):
    try:
        i = task.input_data
        out = check(i["workdir"], i["specs"], i.get("requirements") or "")
    except Exception as exc:
        return fail(task, "swarm_spec_check", exc)
    if not out["ok"] and int(task.iteration or 1) >= PASSES:
        return fail(task, "swarm_spec_check", ValueError(
            f"The spec was still wrong after {PASSES} passes:\n" + out["problems"]), terminal=True)
    return ok(task, out)
