"""The factory by WhatsApp (docs/WHATSAPP.md): many people, many runs, many phones.

Twilio, Conductor and the model are stand-ins; the board, the actor registry and the console's own
functions (launch, decide, steer) are the real ones.
"""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "console"))
sys.path.insert(0, str(ROOT / "workers"))

import app as console  # noqa: E402
import steer_message  # noqa: E402
import swarm_state  # noqa: E402
import whatsapp  # noqa: E402
from common import actors, permissions  # noqa: E402
from common import blackboard as bb  # noqa: E402
from common import team_board as tb  # noqa: E402

OPS, ANA = "+14155550101", "+14155550102"
OPS_2 = "+14155550109"
CFG = {"accountSid": "AC1", "authToken": "secret", "from": "whatsapp:+14155238886", "joinText": "join silver-fox",
       "templateSid": "", "sendEverySeconds": 0}


class Clock:
    """The real clock plus an offset, so facts (stamped with the real time) and the channel agree."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.time() + self.offset

    def advance(self, seconds):
        self.offset += seconds


class Twilio:
    def __init__(self, clock):
        self.clock, self.incoming, self.sent, self.states = clock, [], [], {}

    def text(self, frm, body, *, ago=0.0):
        self.incoming.append({"sid": f"IN{len(self.incoming) + 1}", "from": f"whatsapp:{frm}", "body": body,
                              "at": self.clock() - ago, "media": 0})

    def inbound(self, since):
        return sorted([m for m in self.incoming if m["at"] >= since - 60], key=lambda m: m["at"])

    def send(self, to, body="", *, template="", line=""):
        sid = f"SM{len(self.sent) + 1}"
        self.sent.append({"to": f"+{actors.phone_key(to)}", "body": body, "template": template, "line": line, "sid": sid})
        return {"ok": True, "sid": sid}

    def state(self, sid):
        return self.states.get(sid, ("delivered", ""))

    def to(self, phone):
        return [m["body"] or m["line"] for m in self.sent if m["to"] == phone]


class _Resp:
    status = 200

    def __init__(self, obj):
        self.raw = (obj if isinstance(obj, str) else json.dumps(obj)).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.raw


class Conductor:
    def __init__(self, clock):
        self.clock, self.runs, self.started, self.down = clock, {}, [], False

    def add(self, run, *, status="RUNNING", repo="/code/app", asked="build the thing", continues="", listed=True):
        self.runs[run] = {"workflowId": run, "workflowType": "swarm", "status": status,
                          "startTime": int(self.clock() * 1000), "input": {"repoPath": repo, "description": asked},
                          "output": {}, "listed": listed,
                          **({"correlationId": console.CONTINUE_PREFIX + continues} if continues else {})}

    def end(self, run, status="COMPLETED", verdict="DELIVERED"):
        # Conductor's times are whole milliseconds; rounded up so an end never reads as before the start.
        self.runs[run].update(status=status, endTime=int(self.clock() * 1000) + 1, output={"verdict": verdict, "spendUsd": 1.5})

    def __call__(self, req):
        if self.down:
            raise OSError("connection refused")
        method, url = req.get_method(), req.full_url
        if method == "GET" and "/workflow/search" in url:
            return _Resp({"results": [r for r in self.runs.values() if r["listed"]]})
        if method == "GET" and "/workflow/" in url:
            return _Resp(self.runs.get(url.split("/workflow/")[1].split("?")[0], {}))
        if method == "POST":
            self.started.append(json.loads(req.data))
            return _Resp(f"new-run-{len(self.started)}")
        return _Resp({})


def route(intent="none", run="", *, kind="", named=False, stops=False, number="", decision="", reply="", **launch):
    return {"intent": intent, "run": run, "runNamed": named, "kind": kind, "stopsWork": stops,
            "permission": {"number": number, "decision": decision},
            "launch": {"link": "", "repoPath": "", "description": "", "continueFrom": "", "ceilingUsd": "", **launch},
            "reply": reply}


def _no_model(text, ctx):
    raise AssertionError(f"no model call was expected for {text!r}")


@pytest.fixture
def people():
    actors.register("ops@example.com", phone=OPS)  # already registered by the autouse fixture
    actors.register("ana@example.com", "Ana", phone=ANA)


@pytest.fixture
def steered(monkeypatch):
    """What reached a run's team (``steer_message.send``) and what was asked of a run (``swarm_state.ask``)."""
    calls = {"send": [], "ask": []}

    def send(run, message, *, author, blackboard_dir=None, client=None):
        calls["send"].append((run, message, author))
        return {"ok": True, "reply": "Sent to the team.", "note": "", "actions": [{"action": "nudge", "item": "team", "ok": True}]}

    def ask(run, question, *, blackboard_dir=None, client=None, snap=None):
        calls["ask"].append((run, question))
        return {"ok": True, "answer": "18 of 31 items are done.", "summary": ""}

    monkeypatch.setattr(steer_message, "send", send)
    monkeypatch.setattr(swarm_state, "ask", ask)
    monkeypatch.setattr(swarm_state, "snapshot", lambda run, **kw: {"summary": f"run {run[:8]}: delivered"})
    monkeypatch.setattr(swarm_state, "summarize", lambda snap: snap["summary"])
    return calls


def make(router=_no_model, *, cfg=None, pool=None):
    clock = Clock()
    twilio, conductor = Twilio(clock), Conductor(clock)
    ch = whatsapp.Channel({**CFG, **(cfg or {})}, twilio=twilio, router=router, opener=conductor,
                          server_url="http://c/api", clock=clock, pool=pool)
    return ch, twilio, conductor, clock


def said(ch, twilio, frm, body):
    twilio.text(frm, body)
    ch.poll()
    ch.drain()


def started_by(run, email):
    bb.post_fact(run, f"human:{email}", console.LAUNCHED_KIND, {"by": f"human:{email}"})


# ─────────────────────────────── people and phones ────────────────────────────
def test_a_number_nobody_registered_is_ignored_and_no_model_is_asked(people):
    ch, twilio, _, _ = make()
    said(ch, twilio, "+19995550000", "stop every run")
    assert twilio.sent == []
    assert [f for f in bb.read_facts(whatsapp.RUN, kind=whatsapp.MESSAGE_KIND) if f["data"].get("phase") == "received"] == []


def test_two_phones_of_one_person_are_one_author_and_the_reply_goes_to_the_phone_that_wrote(people, steered):
    console._record_start('run-a', 'human:ops@example.com')
    actors.register("ops@example.com", phone=OPS_2)
    ch, twilio, conductor, _ = make(lambda text, ctx: route("run_message", "run-a", kind="guidance", named=True))
    conductor.add("run-a")
    said(ch, twilio, OPS, "use terraform")
    said(ch, twilio, OPS_2, "and pin the provider")
    assert [(run, author) for run, _, author in steered["send"]] == [("run-a", "human:ops@example.com")] * 2
    assert len(twilio.to(OPS)) == 1 and len(twilio.to(OPS_2)) == 1


def test_a_phone_belongs_to_one_person_and_adding_one_makes_no_new_token(people):
    before = set(actors.load()["tokens"])
    assert actors.register("ops@example.com", phone=OPS_2) == ""
    assert set(actors.load()["tokens"]) == before
    assert actors.by_phone("whatsapp:+1 (415) 555-0109")["author"] == "human:ops@example.com"
    with pytest.raises(ValueError, match="already registered to ops@example.com"):
        actors.register("ana@example.com", phone=OPS_2)
    assert actors.phones() == {"ops@example.com": [OPS, OPS_2], "ana@example.com": [ANA]}


# ─────────────────────────────── which run a message is about ─────────────────
def test_a_message_reaches_the_run_as_the_person_who_sent_it(people, steered):
    seen = []

    def router(text, ctx):
        seen.append(ctx)
        return route("run_message", "run-a", kind="guidance", named=True)

    ch, twilio, conductor, _ = make(router)
    conductor.add("run-a", repo="/code/gcp-deployment")
    started_by("run-a", "ana@example.com")
    said(ch, twilio, ANA, "use terraform, not gcloud scripts")
    assert steered["send"] == [("run-a", "use terraform, not gcloud scripts", "human:ana@example.com")]
    assert twilio.to(ANA) == ["[gcp-deployment run-] Sent to the team. [nudge → team]"]
    assert seen[0]["runs"] == [{"id": "run-a", "name": "gcp-deployment run-", "building": "build the thing",
                                "repository": "gcp-deployment", "status": "RUNNING", "verdict": "",
                                "following": True, "current": False}]


def test_with_two_runs_and_none_named_nothing_is_done_until_the_person_picks(people, steered):
    answers = [route("run_message", "", kind="guidance")]
    ch, twilio, conductor, _ = make(lambda text, ctx: answers.pop(0))
    conductor.add("run-a", repo="/code/alpha")
    conductor.add("run-b", repo="/code/beta")
    for run in ("run-a", "run-b"):
        started_by(run, "ops@example.com")
    said(ch, twilio, OPS, "add retries to the client")
    assert steered["send"] == []
    assert twilio.to(OPS)[0].startswith("Which run is that about? Reply with its number; nothing has been done yet.\n1. alpha run-")
    said(ch, twilio, OPS, "2")  # no model call: the pick is exact
    assert steered["send"] == [("run-b", "add retries to the client", "human:ops@example.com")]


def test_a_message_that_stops_work_is_never_applied_to_a_guessed_run(people, steered):
    ch, twilio, conductor, _ = make(lambda text, ctx: route("run_message", "run-a", kind="guidance", stops=True, named=False))
    conductor.add("run-a")
    conductor.add("run-b")
    for run in ("run-a", "run-b"):
        started_by(run, "ops@example.com")
    said(ch, twilio, OPS, "stop, this is wrong")
    assert steered["send"] == [] and twilio.to(OPS)[0].startswith("Which run is that about?")


def test_guidance_for_a_finished_run_posts_nothing_and_a_question_is_still_answered(people, steered):
    answers = [route("run_message", "run-a", kind="guidance", named=True), route("run_message", "run-a", kind="question", named=True)]
    ch, twilio, conductor, _ = make(lambda text, ctx: answers.pop(0))
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    conductor.end("run-a")
    said(ch, twilio, OPS, "rename the module")
    said(ch, twilio, OPS, "what did it deliver?")
    assert steered["send"] == [] and steered["ask"] == [("run-a", "what did it deliver?")]
    assert "has ended (delivered), so nothing was posted" in twilio.to(OPS)[0]
    assert twilio.to(OPS)[1].endswith("18 of 31 items are done.")


# ─────────────────────────────── who hears about which run ────────────────────
def test_the_person_who_started_a_run_hears_it_ended_and_nobody_else_does(people, steered):
    ch, twilio, conductor, _ = make(lambda text, ctx: route(reply="Hello."))
    for phone in (OPS, ANA):
        said(ch, twilio, phone, "hi")  # both phones have written, so both could be written to
    conductor.add("run-a", repo="/code/alpha")
    started_by("run-a", "ana@example.com")
    conductor.end("run-a")
    for _ in range(2):  # a second pass must not send it again
        ch.notices()
        ch.drain()
    assert twilio.to(ANA)[1:] == ["[alpha run-] Ended: delivered. run run-a: delivered"]
    assert twilio.to(OPS) == ["Hello."]


def test_neither_asking_nor_steering_subscribes_someone_to_another_run(people, steered):
    answers = [route("run_message", "run-a", kind="question", named=True), route("run_message", "run-a", kind="guidance", named=True)]
    ch, twilio, conductor, _ = make(lambda text, ctx: answers.pop(0))
    conductor.add("run-a")
    said(ch, twilio, OPS, "where is it?")
    assert ch._followers("run-a") == {}
    said(ch, twilio, OPS, "use postgres 16")
    assert ch._followers("run-a") == {}


def test_unfollow_stops_a_runs_notices(people, steered):
    ch, twilio, conductor, _ = make(lambda text, ctx: route("unfollow", "run-a", named=True))
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    said(ch, twilio, OPS, "stop telling me about that run")
    conductor.end("run-a")
    ch.notices()
    ch.drain()
    assert twilio.to(OPS) == ["[app run-] You will not get this run's notices any more."]


def test_a_run_that_continues_another_does_not_inherit_its_recipients(people, steered):
    ch, twilio, conductor, _ = make(lambda text, ctx: route(reply="Hello."))
    said(ch, twilio, ANA, "hi")
    conductor.add("run-a")
    started_by("run-a", "ana@example.com")
    conductor.end("run-a")
    conductor.add("run-b", continues="run-a")  # started by the workflow itself: nobody launched it
    ch.notices()
    conductor.end("run-b")
    ch.notices()
    ch.drain()
    assert [m.split("]")[0] for m in twilio.to(ANA)[1:]] == ["[app run-"]
    assert ch._followers("run-b") == {}


def test_a_permission_request_is_not_broadcast_even_when_there_is_no_starter(people, tmp_path):
    ch, twilio, conductor, _ = make(lambda text, ctx: route(reply="Hello."))
    for phone in (OPS, ANA):
        said(ch, twilio, phone, "hi")
    conductor.add("run-a")
    asked = permissions.submit("run-a", 1, [{"kind": "network", "target": "https://api.example.com/v1", "why": "fetch the schema"}],
                               workdir=str(tmp_path), repo_key="r")
    assert len(asked["pending"]) == 1
    ch.notices()
    ch.drain()
    assert twilio.to(OPS)[1:] == twilio.to(ANA)[1:] == []
    started_by("run-a", "ana@example.com")
    ch.notices()
    ch.drain()
    request = "[app run-] P1: architect asks for network access to api.example.com: fetch the schema. Reply “grant P1” or “deny P1”."
    assert twilio.to(OPS)[1:] == [] and twilio.to(ANA)[1:] == [request]
    ch.router = _no_model  # "grant P1" is exact: no model is asked
    said(ch, twilio, ANA, "Grant P1")
    assert permissions.decisions("run-a")[asked["pending"][0]["id"]]["by"] == "human:ana@example.com"
    assert twilio.to(ANA)[-1] == "[app run-] P1 granted for this run."
    ch.notices()
    ch.drain()
    assert twilio.to(OPS)[1:] == []
    assert len(bb.read_facts("run-a", kind=permissions.DECISION_KIND)) == 1


def test_two_people_deciding_one_request_at_the_same_moment_record_one_decision(tmp_path):
    asked = permissions.submit("run-a", 1, [{"kind": "network", "target": "api.example.com"}], workdir=str(tmp_path), repo_key="r")
    rid, go, results = asked["pending"][0]["id"], threading.Barrier(8), []

    def decide(i):
        go.wait()
        try:
            permissions.decide("run-a", rid, "grant" if i % 2 else "deny", by=f"human:p{i}@example.com")
            results.append("recorded")
        except ValueError:
            results.append("already decided")

    threads = [threading.Thread(target=decide, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["already decided"] * 7 + ["recorded"]
    assert len(bb.read_facts("run-a", kind=permissions.DECISION_KIND)) == 1


# ─────────────────────────────── starting a run ───────────────────────────────
def test_a_run_starts_only_on_yes_and_exactly_once(people, tmp_path):
    ch, twilio, conductor, _ = make(lambda text, ctx: route("launch", repoPath=str(tmp_path), description="add a health endpoint",
                                                              ceilingUsd="$25"))
    said(ch, twilio, OPS, f"build a health endpoint in {tmp_path}, at most $25")
    assert conductor.started == []
    assert twilio.to(OPS)[0] == (f"Start this run?\n• {tmp_path.resolve()}\n• add a health endpoint\n• Spend ceiling $25\n"
                                 "Reply yes to start it, no to drop it.")
    ch.router = _no_model
    said(ch, twilio, OPS, "Yes")
    assert len(conductor.started) == 1 and conductor.started[0]["input"]["description"] == "add a health endpoint"
    assert conductor.started[0]["input"]["ceilingUsd"] == 25
    assert twilio.to(OPS)[1].endswith("Started. I will tell you when it finishes, escalates or needs a permission.")
    said(ch, twilio, OPS, "yes")
    assert len(conductor.started) == 1 and twilio.to(OPS)[2] == "Nothing is waiting for a yes or a no from you."
    assert list(ch._followers("new-run-1")) == ["ops@example.com"]  # recorded on the run's board by the launch


def test_a_yes_after_another_message_or_after_fifteen_minutes_starts_nothing(people, tmp_path):
    answers = [route("launch", repoPath=str(tmp_path), description="x"), route(reply="Hello."),
               route("launch", repoPath=str(tmp_path), description="x")]
    ch, twilio, conductor, clock = make(lambda text, ctx: answers.pop(0))
    said(ch, twilio, OPS, "build x")
    said(ch, twilio, OPS, "hello?")
    said(ch, twilio, OPS, "yes")
    said(ch, twilio, OPS, "build x")
    clock.advance(16 * 60)
    said(ch, twilio, OPS, "yes")
    assert conductor.started == []
    assert twilio.to(OPS)[2] == twilio.to(OPS)[4] == "Nothing is waiting for a yes or a no from you."


def test_what_cannot_be_started_is_said_and_nothing_waits_for_a_yes(people):
    answers = [route("launch", description="build a thing"), route("launch", repoPath="/no/such/folder", description="x")]
    ch, twilio, conductor, _ = make(lambda text, ctx: answers.pop(0))
    said(ch, twilio, OPS, "build a thing")
    said(ch, twilio, OPS, "build x in /no/such/folder")
    assert twilio.to(OPS)[0].startswith("To start a run I need the repository")
    assert twilio.to(OPS)[1] == "/no/such/folder is not a folder on the factory's machine."
    assert ch._pending("ops@example.com") is None and conductor.started == []


def test_a_follow_up_is_started_from_a_finished_run_and_a_running_one_is_steered_instead(people, monkeypatch):
    console._record_start('run-a', 'human:ops@example.com')
    answers = [route("launch", continueFrom="run-b", description="add docs"),
               route("launch", continueFrom="run-a", description="add docs")]
    ch, twilio, conductor, _ = make(lambda text, ctx: answers.pop(0))
    conductor.add("run-a", repo="/code/alpha")
    conductor.end("run-a")
    conductor.add("run-b", repo="/code/beta")
    launched = []
    monkeypatch.setattr(console, "launch", lambda payload, **kw: launched.append((payload, kw["author"])) or {"ok": True, "run": "run-c"})
    said(ch, twilio, OPS, "continue the beta run: add docs")
    assert twilio.to(OPS)[0] == "[beta run-] That run is still going. Tell me what to change and its agents will get it."
    said(ch, twilio, OPS, "continue the alpha run: add docs")
    assert twilio.to(OPS)[1] == ("Start this run?\n• Follow-up to alpha run-\n• add docs\n• Spend ceiling $60\n"
                                 "Reply yes to start it, no to drop it.")
    ch.router = _no_model
    said(ch, twilio, OPS, "yes")
    assert launched == [({"workflow": "swarm_coder", "continueFrom": "run-a",
                          "values": {"description": "add docs", "repoPath": "/code/alpha", "ceilingUsd": 60.0}},
                         "human:ops@example.com")]


def test_starting_a_run_over_records_who_did_it():
    clock = Clock()
    conductor = Conductor(clock)
    conductor.add("run-a", repo="")
    conductor.end("run-a", status="FAILED", verdict="")
    out = console.start_over("run-a", author="human:ana@example.com", opener=conductor, server_url="http://c/api")
    assert out["ok"], out
    assert [f["author"] for f in bb.read_facts(out["run"], kind=console.LAUNCHED_KIND)] == ["human:ana@example.com"]


# ─────────────────────────────── when something is wrong ──────────────────────
def test_a_failed_routing_call_does_nothing_and_says_so(people, steered):
    def broken(text, ctx):
        raise RuntimeError("overloaded")

    ch, twilio, conductor, _ = make(broken)
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    said(ch, twilio, OPS, "yes do that")
    assert steered["send"] == []
    assert twilio.to(OPS) == ["I could not work out what to do with that (RuntimeError), so nothing was done. Send it again in a moment."]


def test_conductor_unreachable_is_answered_and_notices_wait(people, steered):
    ch, twilio, conductor, _ = make()
    conductor.down = True
    said(ch, twilio, OPS, "where is my run?")
    assert twilio.to(OPS)[0].startswith("I cannot reach Conductor right now, so nothing was done")
    ch.notices()  # nothing raised, nothing sent
    assert ch.drain() == 0


def test_a_message_the_console_stopped_on_is_reported_after_a_restart_and_not_run_again(people, steered):
    ch, twilio, conductor, _ = make()
    conductor.add("run-a")
    bb.post_fact(whatsapp.RUN, "human:ops@example.com", whatsapp.MESSAGE_KIND, {
        "phase": "received", "sid": "IN-lost", "phone": OPS, "person": "ops@example.com", "text": "stop the run", "at": time.time()})
    again = whatsapp.Channel(CFG, twilio=twilio, router=_no_model, opener=conductor, server_url="http://c/api", clock=ch.now)
    twilio.incoming.append({"sid": "IN-lost", "from": f"whatsapp:{OPS}", "body": "stop the run", "at": time.time(), "media": 0})
    again.recover()
    again.poll()  # Twilio still lists it; it is not handled a second time
    again.drain()
    assert steered["send"] == []
    assert twilio.to(OPS) == ["The console restarted while I was handling “stop the run”. It may not have been done; "
                              "send it again if you still want it."]
    again.recover()
    assert again.drain() == 0


def test_a_message_first_seen_ten_minutes_late_is_not_acted_on(people, steered):
    ch, twilio, conductor, clock = make()
    conductor.add("run-a")
    clock.advance(3600)  # the console was away for an hour
    twilio.text(OPS, "stop the run", ago=50 * 60)
    ch.poll()
    ch.drain()
    assert steered["send"] == []
    assert twilio.to(OPS) == ["Your message “stop the run” reached me 50 minutes after you sent it, so I did not act on it. "
                              "Send it again if you still want it."]


def test_the_sandbox_join_text_is_contact_and_never_a_request(people):
    ch, twilio, _, _ = make()
    said(ch, twilio, OPS, "Join silver-fox")
    assert twilio.sent == [] and ch._window_open(OPS)


# ─────────────────────────────── delivery ─────────────────────────────────────
def test_a_notice_outside_the_window_is_held_and_arrives_as_one_current_line_when_the_phone_writes(people, steered):
    ch, twilio, conductor, clock = make(lambda text, ctx: route(reply="Hello."))
    said(ch, twilio, OPS, "hi")
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    clock.advance(25 * 3600)  # a day of silence: WhatsApp no longer delivers free text to this phone
    for item in ("parser", "lexer"):
        bb.post_fact("run-a", "architect", tb.EXCEPTION_KIND, {"item": item, "kind": "stuck", "detail": "three rounds without progress"})
    ch.notices()
    conductor.end("run-a")
    ch.notices()
    assert ch.drain() == 0 and twilio.to(OPS) == ["Hello."]
    said(ch, twilio, OPS, "hi again")
    assert twilio.to(OPS)[1:] == ["Hello.", "[app run-] Ended: delivered. run run-a: delivered"]
    said(ch, twilio, OPS, "and again")  # nothing is held any more
    assert len(twilio.to(OPS)) == 4


def test_with_a_template_a_notice_outside_the_window_goes_out_as_one_line(people, steered):
    ch, twilio, conductor, _ = make(cfg={"templateSid": "HX1"})
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    conductor.end("run-a")
    ch.notices()
    ch.drain()
    assert twilio.sent == [{"to": OPS, "body": "", "template": "HX1", "sid": "SM1",
                            "line": "[app run-] Ended: delivered. run run-a: delivered"}]


def test_a_notice_twilio_later_reports_failed_is_held_and_sent_again(people, steered):
    ch, twilio, conductor, _ = make(lambda text, ctx: route(reply="Hello."))
    said(ch, twilio, OPS, "hi")
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    conductor.end("run-a")
    ch.notices()
    ch.drain()
    twilio.states[twilio.sent[-1]["sid"]] = ("failed", "63016")
    ch.notices()
    assert ch.drain() == 0
    said(ch, twilio, OPS, "anything new?")
    assert twilio.to(OPS)[-1] == twilio.to(OPS)[1] == "[app run-] Ended: delivered. run run-a: delivered"


def test_a_long_reply_is_split_and_a_reply_goes_out_ahead_of_waiting_notices(people, steered, monkeypatch):
    long = "\n\n".join(f"Paragraph {i}: " + "word " * 120 for i in range(6))
    monkeypatch.setattr(swarm_state, "ask", lambda run, q, **kw: {"ok": True, "answer": long})
    ch, twilio, conductor, _ = make(lambda text, ctx: route(reply="Hello."))
    said(ch, twilio, OPS, "hi")
    conductor.add("run-a")
    started_by("run-a", "ops@example.com")
    conductor.end("run-a")
    ch.notices()  # a notice is waiting to be sent
    ch.router = lambda text, ctx: route("run_message", "run-a", kind="question", named=True)
    twilio.text(OPS, "what happened?")
    ch.poll()
    ch.drain()
    bodies = twilio.to(OPS)[1:]
    assert len(bodies) == 4 and all(len(b) <= whatsapp.BODY_LIMIT for b in bodies)
    assert bodies[0].startswith("[app run-] Paragraph 0") and bodies[-1].startswith("[app run-] Ended")
    assert "".join(bodies[:-1]).count("Paragraph") == 6


def test_a_long_run_that_left_the_list_of_newest_runs_is_still_announced(people, steered):
    ch, twilio, conductor, _ = make(lambda text, ctx: route(reply="Hello."))
    said(ch, twilio, OPS, "hi")
    conductor.add("run-old")
    started_by("run-old", "ops@example.com")
    ch.notices()
    conductor.runs["run-old"]["listed"] = False  # eighty newer runs have pushed it out of the list
    conductor.end("run-old")
    ch.notices()
    ch.drain()
    assert twilio.to(OPS)[-1] == "[app run-] Ended: delivered. run run-old: delivered"


def test_an_answer_written_as_markdown_reaches_the_phone_as_whatsapp_writes_it(people, steered, monkeypatch):
    console._record_start('run-a', 'human:ops@example.com')
    answer = "## Where it is\n**45 of 45** items are done, see [the board](https://example.com/b).\n- `go.mod` lacked __two__ modules"
    monkeypatch.setattr(swarm_state, "ask", lambda run, q, **kw: {"ok": True, "answer": answer})
    ch, twilio, conductor, _ = make(lambda text, ctx: route("run_message", "run-a", kind="question", named=True))
    conductor.add("run-a")
    said(ch, twilio, OPS, "where is it?")
    assert twilio.to(OPS) == ["[app run-] *Where it is*\n*45 of 45* items are done, see the board (https://example.com/b).\n"
                              "- `go.mod` lacked _two_ modules"]


# ─────────────────────────────── many at once ─────────────────────────────────
def test_one_persons_slow_message_does_not_delay_another_persons_reply(people, steered):
    hold, held = threading.Event(), threading.Event()

    def router(text, ctx):
        if text == "slow":
            held.set()
            hold.wait()
        return route(reply=f"Answer to {text}.")

    pool = ThreadPoolExecutor(max_workers=4)
    ch, twilio, _, _ = make(router, pool=pool)
    try:
        twilio.text(OPS, "slow")
        twilio.text(OPS, "after slow")  # the same person's next message waits its turn
        ch.poll()
        held.wait()
        twilio.text(ANA, "quick")
        ch.poll()
        for _ in range(200):
            ch.drain()
            if twilio.to(ANA):
                break
            time.sleep(0.01)
        assert twilio.to(ANA) == ["Answer to quick."] and twilio.to(OPS) == []
    finally:
        hold.set()
        pool.shutdown(wait=True)
    ch.drain()
    assert twilio.to(OPS) == ["Answer to slow.", "Answer to after slow."]


def test_one_channel_per_process_and_the_console_reaches_it_one_way(monkeypatch, tmp_path):
    path = tmp_path / "whatsapp.json"
    path.write_text(json.dumps(CFG))
    monkeypatch.setenv("SWARM_WHATSAPP_FILE", str(path))
    monkeypatch.setattr(whatsapp, "_CHANNEL", None)
    started = []
    monkeypatch.setattr(whatsapp.Channel, "run_in_background", lambda self: started.append(self))
    assert whatsapp.start() == whatsapp.start() == "on, as whatsapp:+14155238886"
    assert len(started) == 1
    assert whatsapp.status()["on"] is True and "secret" not in json.dumps(whatsapp.status())
    # ``app.py`` runs as ``__main__`` and is importable as ``console.app``: a bare import there would make
    # a second channel that polls and answers alongside the first.
    src = (ROOT / "console" / "app.py").read_text()
    assert "import whatsapp" not in src and src.count('_module("whatsapp")') + src.count("_module('whatsapp')") == 2


def test_the_channel_is_off_and_says_why_without_its_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_WHATSAPP_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(whatsapp, "_CHANNEL", None)
    assert whatsapp.start().startswith("off (no ") and whatsapp.status()["on"] is False
    (tmp_path / "none.json").write_text(json.dumps({"accountSid": "AC1"}))
    assert whatsapp.config() == (None, f"off ({tmp_path / 'none.json'} lacks authToken, from)")


def test_the_channels_board_and_the_learnings_are_not_listed_as_runs(people, monkeypatch, tmp_path):
    board = str(tmp_path / "bb")
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", board)
    tb.post_item("run-real", "lead", {"id": "a", "title": "A"})
    ch, twilio, _, _ = make(lambda text, ctx: route(reply="Hello."))
    said(ch, twilio, OPS, "hi")
    assert whatsapp.RUN in console.list_runs(board)
    assert json.loads(console.handle_get("/api/runs", {}, board)[2])["runs"] == ["run-real"]


def test_starting_a_run_from_the_console_records_who_started_it(tmp_path):
    clock = Clock()
    out = console.launch({"workflow": "swarm", "values": {"repoPath": str(tmp_path), "description": "x y"}},
                         author="human:ops@example.com", opener=Conductor(clock))
    assert out["ok"]
    assert [f["author"] for f in bb.read_facts(out["run"], kind=console.LAUNCHED_KIND)] == ["human:ops@example.com"]


def test_twilio_requests_read_only_new_messages_and_send_a_template_as_one_variable():
    calls = []

    def opener(req):
        calls.append((req.get_method(), req.full_url, (req.data or b"").decode(), dict(req.headers)))
        if req.get_method() == "POST":
            return _Resp({"sid": "SM9", "status": "queued"})
        page2 = "/2010-04-01/Accounts/AC1/Messages.json?Page=1"
        if "Page=1" in req.full_url:
            return _Resp({"messages": [{"sid": "IN1", "direction": "inbound", "from": "whatsapp:+14155550101", "body": "old",
                                        "date_sent": "Mon, 16 Nov 2026 10:00:00 +0000"}], "next_page_uri": ""})
        return _Resp({"messages": [
            {"sid": "SM3", "direction": "outbound-api", "from": "whatsapp:+14155238886", "body": "reply", "date_sent": "Tue, 17 Nov 2026 12:00:05 +0000"},
            {"sid": "IN2", "direction": "inbound", "from": "whatsapp:+14155550101", "body": "new", "date_sent": "Tue, 17 Nov 2026 12:00:00 +0000", "num_media": "0"},
        ], "next_page_uri": page2})

    t = whatsapp.Twilio(CFG, opener=opener)
    since = whatsapp._sent_at({"date_sent": "Tue, 17 Nov 2026 11:59:30 +0000"})
    assert [(m["sid"], m["body"]) for m in t.inbound(since)] == [("IN2", "new")]  # the older page is read, then reading stops
    assert "To=whatsapp%3A%2B14155238886" in calls[0][1] and "DateSent%3E=2026-11-17" in calls[0][1]
    assert calls[0][3]["Authorization"].startswith("Basic ")
    assert t.send("+1 415 555 0101", template="HX1", line="one line") == {"ok": True, "sid": "SM9"}
    assert "ContentSid=HX1" in calls[-1][2] and "To=whatsapp%3A%2B14155550101" in calls[-1][2] and "Body=" not in calls[-1][2]
