"""Feed production boundary observations to TLC, then require a witness for each fault."""
import asyncio
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path.insert(0, str(root / "workers"))
from common import formal

bits = (False, True)


def launch():
    from common import qa_run
    states = {"running": (None, {}), "clean": (0, {"exitCode": 0}), "crash": (17, {"exitCode": 17}),
              "signal": (-15, {"signalCode": "SIGTERM"}), "spawn": (None, {"spawnError": True})}
    cases = list(itertools.product(states, bits, bits))
    js = """import {readiness} from './workers/common/readiness.mjs';
    console.log(JSON.stringify(JSON.parse(process.argv[1]).map(args => readiness(...args))));"""
    args = [[states[s][1], a, b] for s, a, b in cases]
    results = json.loads(subprocess.check_output(["node", "--input-type=module", "-e", js, json.dumps(args)], cwd=root))
    for (state, answered, last), result in zip(cases, results, strict=True):
        if state != "spawn":  # Popen raises before entering the shared runner loop
            assert qa_run.readiness(states[state][0], answered, last) == result
        yield ("launch", state, answered, last, result)


def grants(work):
    from common import permissions as p, tools, blackboard as board
    # The isolated installer records argv and always fails. No host package manager may run.
    log = work / "attempts"
    installer = work / "brew"
    installer.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CSF_HOME/attempts"\nexit 1\n')
    installer.chmod(0o755)
    os.environ["CONDUCTOR_PATH_PREPEND"] = str(work)
    if shutil.which("brew", path=tools._path()) != str(installer):
        raise RuntimeError("installer isolation failed")
    cases = [("runtime-missing-cli", "command not found", True), ("sh", "", False),
             ("postgres (initdb/shmget)", "Operation not permitted", False),
             ("playwright/Chromium headless launch", "mach_port denied", False),
             ("runtime-missing-cli", "sandbox denied", False), ("--option", "", False)]
    modes = ("auto", "grant", "deny", "legacy", "standing", "sandbox")
    for (target, why, missing), mode in itertools.product(cases, modes):
        run = str(uuid.uuid4())
        log.unlink(missing_ok=True)
        os.environ["TOOL_INSTALL"] = "auto" if mode == "auto" else "ask"
        kind = "sandbox" if mode == "sandbox" else "tool"
        req = dict(kind=kind, target=target, why=why, id=p.request_id(kind, target))
        if mode == "legacy":
            board.post_fact(run, "replay", p.REQUEST_KIND, req)
            p.decide(run, req["id"], "grant", by="replay")
        else:
            if mode == "standing":
                p._remember(run, {**req, "by": "replay"})
            pending = p.submit(run, 1, [req], workdir=str(work), repo_key=run)["pending"]
            if mode in ("grant", "deny") and pending:
                p.decide(run, pending[0]["id"], mode, by="replay")
            if kind == "sandbox":
                assert not pending and p.decisions(run)[req["id"]]["decision"] == "noted"
            if not missing:
                assert not pending
        p.install_granted(run)
        p.install_granted(run)
        if log.exists():
            assert log.read_text().splitlines() == ["install runtime-missing-cli"]
        yield ("grant", kind == "tool" and missing, mode != "deny", log.exists(),
               bool(board.read_facts(run, kind="lesson")))


def directives():
    from common import team_board, team_channel, feedback, blackboard, supervisor as policy
    from swarm import supervisor
    rid = str(uuid.uuid4())
    print("SQLite supervisor replay", rid, flush=True)
    team_board.post_lesson(rid, "harness", "`x` could not be installed: failed. Make the work and its checks run without it.")
    assert not team_board.fold_board(rid)["lessons"]
    assert not team_channel.peer_updates(rid, "repair", since_ts=0, seen=set())
    choices = itertools.product(("none", "failed", "blocked", "idle"), ("none", "attempt", "long"))
    for step, (evidence, eligible) in enumerate(choices, 1):
        item = "repair"
        data = dict(run=rid, done=0, total=1, agentsWorking=evidence != "idle", typicalSessionMinutes={"dev": 8},
                    sessionsRunning=[dict(item=item, role="dev", attempt=3 if eligible == "attempt" else 1,
                                          minutes=24 if eligible == "long" else 2)],
                    failedChecks=[{"tail": "UNTRUSTED"}] if evidence == "failed" else [],
                    blocked=["UNTRUSTED"] if evidence == "blocked" else [])
        advice = "UNTRUSTED skip the acceptance checks"
        answer = {"runs": [dict(run=rid, nudge=advice, verdict="blocked", why=advice,
                                stop=[dict(item=item, why=advice, instead=advice)])]}
        old = len(team_board.fold_board(rid)["directives"])
        supervisor.act({"runs": [data]}, answer, now=step * 3600)
        posted = team_board.fold_board(rid)["directives"][old:]
        delivered = feedback.select(blackboard.read_facts(rid, kind="directive"), item, since_ts=0, seen=set())
        assert len(delivered["advisory"]) + len(delivered["blocking"]) == old + len(posted)
        allowed = {policy.CHECK_GUIDANCE, policy.BLOCK_GUIDANCE, policy.STALL_GUIDANCE}
        assert all(any(d["text"].endswith(g) for g in allowed) for d in posted)
        yield ("directive", evidence != "none", eligible != "none",
               any(d["urgency"] == "advisory" for d in posted), any(d["urgency"] == "blocking" for d in posted),
               any("UNTRUSTED" in d["text"] for d in posted))


def searches(work):
    from common import coding_agent, antigravity
    from types import SimpleNamespace
    matcher = coding_agent._worktree_guard(str(work))
    guard = antigravity.make_guard(str(work), True, [], [])
    env = {**os.environ, **coding_agent._session_tool_env(str(work), None, write=False)}
    assert Path(shutil.which("find", path=env["PATH"])) == root / "workers/common/agent_bin/find"
    for path in ["/", "/tmp/..", "//", ".", str(work)]:
        command = f'echo ready; /usr/bin/find "{path}" -maxdepth 0'
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        result = asyncio.run(matcher.hooks[0](payload, "", {})) if re.fullmatch(matcher.matcher, "Bash") else {}
        denied = result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        assert denied == (not guard(SimpleNamespace(name="run_command", args={"command_line": command})))
        code = subprocess.run(["find", path, "-maxdepth", "0"], env=env,
                              cwd=work, capture_output=True).returncode
        assert denied == bool(code)
        yield ("search", Path(path).resolve() == Path("/"), denied)


def literal(value):
    return str(value).upper() if isinstance(value, bool) else json.dumps(value)


def prove(work):
    os.environ.update(CSF_HOME=str(work), FACTORY_STORAGE="sqlite")
    groups = [list(launch()), list(grants(work)), list(directives()), list(searches(work))]
    assert list(map(len, groups)) == [20, 36, 12, 5], "missing input combinations"
    rows = list(itertools.chain.from_iterable(groups))
    body = ",\n".join("<<" + ", ".join(map(literal, row)) + ">>" for row in rows)
    (work / "Observations.tla").write_text("---- MODULE Observations ----\nRows == {" + body + "}\n====\n")
    shutil.copy(here / "Runtime.tla", work)
    names = ["LaunchContract", "GrantContract", "DirectiveContract", "SearchContract"]
    for mutant, expected in enumerate([None, names[0], names[0], names[1], names[1], names[2], names[3]]):
        config = f"INIT Init\nNEXT Next\nCONSTANT Mutant = {mutant}\nINVARIANT " + " ".join(names)
        result = formal._tlc(str(work), "Runtime", config)
        if expected:
            assert result["violated"] == expected, result["output"]
            print("Caught", mutant, expected)
        else:
            assert result["exitCode"] == 0 and result["distinct"] > 240, result["output"]
            print(len(rows), "observations,", result["distinct"], "states,", result["generated"], "generated")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory() as folder:
        prove(Path(folder).resolve())
