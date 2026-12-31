"""The factory by WhatsApp (docs/WHATSAPP.md): ask about a run, steer it, start one, decide a permission
request and hear what happened, from a phone.

This is a transport in front of what the console already does. A message from a registered person's
phone is that person writing (``human:<email>``); what it does is done by the console's own functions:
``steer_message.send`` (guidance and questions for one run), ``swarm_state.ask``, ``app.launch`` and
``app.decide_permission``. Nothing here is a second way to change a run.

Messages travel through Twilio's WhatsApp API. Incoming ones are read by polling Twilio's message list,
so the console needs no public address. The channel keeps no state of its own: what it has received,
done and sent is on the blackboard under ``RUN`` (two fact kinds), and everything else — who follows
which run, the run a person is talking about, a launch waiting for "yes", which notices went out — is
read back from those facts, so a restart loses nothing.

Many people, runs and phones: a person may have several phones and a phone has one person; a run's
notices go to the people who follow it (who started it, who steered it, who said "follow"); a message
that names no run is never applied to a guessed one when it would stop work; each person's messages are
handled in order and different people in parallel.
"""

from __future__ import annotations

import base64
import email.utils
import heapq
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path

_WORKERS = Path(__file__).resolve().parents[1] / "workers"
if str(_WORKERS) not in sys.path:
    sys.path.insert(0, str(_WORKERS))

from common import actors, permissions, team_board, worker_domain  # noqa: E402
from common import blackboard as bb  # noqa: E402

RUN = "_whatsapp"  # the channel's own board; an id starting with "_" is never listed as a run
MESSAGE_KIND, NOTICE_KIND = "wa_message", "wa_notice"
POLL_SECONDS = 3.0
NOTICE_SECONDS = 15.0
LATE_SECONDS = 600  # a message first seen this long after it was sent is reported, not acted on
PENDING_SECONDS = 900  # how long a "yes?" or a "which run?" stays open
WINDOW_SECONDS = 24 * 3600 - 300  # WhatsApp lets a business write freely for 24 h after a phone's last message
BODY_LIMIT = 1500  # Twilio refuses a body over 1,600 characters
TERMINAL = {"COMPLETED", "FAILED", "TERMINATED", "TIMED_OUT"}
YES = {"yes", "y", "yep", "yeah", "ok", "okay", "go", "go ahead", "start", "start it", "do it", "confirm"}
NO = {"no", "n", "nope", "cancel", "don't", "dont"}
GRANT = {"grant", "allow", "approve"}
# "grant P3 40" adds $40 to a run that is out of budget (common/permissions.py ``budget``).
_DECISION = re.compile(r"^(grant|allow|approve|deny|refuse|reject)\s+p?\s*(\d+)(?:\s+\$?(\d+(?:\.\d+)?))?$")
HELP = ("Text me about a run: ask where it is, or say what to change. Say “runs” to list them, "
        "“follow” or “unfollow” a run, or tell me a repository and what to build to start one.")


def _console():
    try:
        from . import app
    except ImportError:  # loaded as a top-level module next to app.py (the tests, a plain script)
        import app
    return app


def _steer():
    try:
        from . import steer_message
    except ImportError:
        import steer_message
    return steer_message


def _state_mod():
    try:
        from . import swarm_state
    except ImportError:
        import swarm_state
    return swarm_state


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower()).strip(" .!?")


def _clip(text: str, n: int = 80) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _epoch(value) -> float:
    """Conductor gives a time as epoch milliseconds (a run) or an ISO string (the search index)."""
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def plain_marks(text: str) -> str:
    """Markdown as WhatsApp writes it: bold is one asterisk, a heading is a bold line, a link is its text
    and address. The console's answers come as Markdown, which a phone showed as stray ``**``."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", str(text or ""))
    text = re.sub(r"(?m)^#{1,6}\s+(.+?)\s*#*$", r"*\1*", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    return re.sub(r"__(.+?)__", r"_\1_", text)


def split(text: str, limit: int = BODY_LIMIT) -> list[str]:
    """A long text as several messages, cut at a paragraph, a line or a word, in that order."""
    text, parts = str(text or "").strip(), []
    while len(text) > limit:
        cut = max(text.rfind("\n\n", 0, limit), text.rfind("\n", 0, limit))
        if cut < limit // 2:
            cut = text.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return [*parts, text] if text else parts


# ─────────────────────────────── configuration ────────────────────────────────
def _config_path() -> str:
    return os.path.expanduser(os.environ.get("SWARM_WHATSAPP_FILE") or os.path.join("~", ".conductor-code", "whatsapp.json"))


def config() -> tuple[dict | None, str]:
    """The channel's settings, or None and why it is off."""
    path = _config_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None, f"off (no {path}; docs/WHATSAPP.md says what goes in it)"
    except (OSError, ValueError) as e:
        return None, f"off ({path} cannot be read: {e})"
    if not isinstance(data, dict):
        return None, f"off ({path} is not a JSON object)"
    missing = [k for k in ("accountSid", "authToken", "from") if not str(data.get(k) or "").strip()]
    if missing:
        return None, f"off ({path} lacks {', '.join(missing)})"
    sender = str(data["from"]).strip()
    return {"accountSid": str(data["accountSid"]).strip(), "authToken": str(data["authToken"]).strip(),
            "from": sender if sender.startswith("whatsapp:") else f"whatsapp:{sender}",
            "joinText": str(data.get("joinText") or "").strip(),
            "templateSid": str(data.get("templateSid") or "").strip(),
            "sendEverySeconds": float(data.get("sendEverySeconds") or 3)}, ""


# ─────────────────────────────── Twilio ───────────────────────────────────────
class Twilio:
    """The three Twilio calls the channel makes. No call carries a deadline (AGENTS.md): Twilio answers
    or the connection fails, and the Settings page shows when the last poll finished."""

    BASE = "https://api.twilio.com"

    def __init__(self, cfg: dict, opener=None):
        self.sid, self.sender, self.opener = cfg["accountSid"], cfg["from"], opener
        self._auth = "Basic " + base64.b64encode(f"{cfg['accountSid']}:{cfg['authToken']}".encode()).decode()

    def _call(self, method: str, path: str, form: dict | None = None) -> tuple[int, dict]:
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        headers = {"Authorization": self._auth,
                   **({"Content-Type": "application/x-www-form-urlencoded"} if data else {})}
        req = urllib.request.Request(self.BASE + path, data=data, method=method, headers=headers)
        try:
            with (self.opener or urllib.request.urlopen)(req) as resp:  # noqa: S310 - Twilio's fixed address
                raw, status = resp.read(), getattr(resp, "status", 200)
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        try:
            body = json.loads((raw or b"").decode("utf-8") or "{}")
        except ValueError:
            body = {"message": (raw or b"").decode("utf-8", "replace")[:300]}
        return status, body if isinstance(body, dict) else {}

    def send(self, to: str, body: str = "", *, template: str = "", line: str = "") -> dict:
        """Send free text, or ``line`` through an approved template (the only thing WhatsApp delivers to
        a phone that has not written for 24 hours)."""
        form = {"From": self.sender, "To": f"whatsapp:+{actors.phone_key(to)}"}
        if template:
            form.update({"ContentSid": template, "ContentVariables": json.dumps({"1": line})})
        else:
            form["Body"] = body
        status, out = self._call("POST", f"/2010-04-01/Accounts/{self.sid}/Messages.json", form)
        if status not in (200, 201) or not out.get("sid"):
            return {"ok": False, "error": f"Twilio answered {status}: {out.get('message') or out.get('code') or out}"}
        return {"ok": True, "sid": str(out["sid"])}

    def inbound(self, since: float) -> list[dict]:
        """Messages sent to the factory's number at or after ``since`` (with a minute of overlap), oldest
        first. Twilio lists newest first, so reading stops at the first message older than that."""
        floor = since - 60
        query = urllib.parse.urlencode({"To": self.sender, "DateSent>": time.strftime("%Y-%m-%d", time.gmtime(floor)),
                                        "PageSize": 100})
        path, out = f"/2010-04-01/Accounts/{self.sid}/Messages.json?{query}", []
        while path:
            status, body = self._call("GET", path)
            if status != 200:
                raise RuntimeError(f"Twilio's message list answered {status}: {body.get('message') or body}")
            for m in body.get("messages") or []:
                at = _sent_at(m)
                if at < floor:
                    return sorted(out, key=lambda x: x["at"])
                if str(m.get("direction")) == "inbound":
                    out.append({"sid": str(m.get("sid")), "from": str(m.get("from") or ""),
                                "body": str(m.get("body") or ""), "at": at,
                                "media": int(m.get("num_media") or 0)})
            path = str(body.get("next_page_uri") or "")
        return sorted(out, key=lambda x: x["at"])

    def state(self, sid: str) -> tuple[str, str]:
        """A sent message's delivery status and error code, as Twilio reports them now."""
        status, body = self._call("GET", f"/2010-04-01/Accounts/{self.sid}/Messages/{sid}.json")
        if status != 200:
            return "", ""
        return str(body.get("status") or ""), str(body.get("error_code") or "")


def _sent_at(m: dict) -> float:
    for key in ("date_sent", "date_created"):
        try:
            return email.utils.parsedate_to_datetime(str(m.get(key))).timestamp()
        except (TypeError, ValueError):
            continue
    return 0.0


class Outbox:
    """What is waiting to be sent, replies ahead of notices: a burst of notices does not delay an answer."""

    REPLY, NOTICE = 0, 1

    def __init__(self):
        self._items, self._n, self._ready = [], 0, threading.Condition()

    def put(self, priority: int, job) -> None:
        with self._ready:
            heapq.heappush(self._items, (priority, self._n, job))
            self._n += 1
            self._ready.notify()

    def take(self, wait: bool = True):
        with self._ready:
            while not self._items:
                if not wait:
                    return None
                self._ready.wait()
            return heapq.heappop(self._items)[2]


# ─────────────────────────────── routing a message ────────────────────────────
_ROUTE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["intent", "run", "runNamed", "kind", "stopsWork", "permission", "launch", "reply"],
    "properties": {
        "intent": {"type": "string", "enum": ["run_message", "permission", "launch", "runs", "follow", "unfollow", "none"]},
        "run": {"type": "string"},
        "runNamed": {"type": "boolean"},
        "kind": {"type": "string", "enum": ["question", "guidance", ""]},
        "stopsWork": {"type": "boolean"},
        "permission": {"type": "object", "additionalProperties": False, "required": ["number", "decision"],
                       "properties": {"number": {"type": "string"},
                                      "decision": {"type": "string", "enum": ["grant", "deny", ""]}}},
        "launch": {"type": "object", "additionalProperties": False,
                   "required": ["link", "repoPath", "description", "continueFrom", "ceilingUsd"],
                   "properties": {"link": {"type": "string"}, "repoPath": {"type": "string"},
                                  "description": {"type": "string"}, "continueFrom": {"type": "string"},
                                  "ceilingUsd": {"type": "string"}}},
        "reply": {"type": "string"},
    },
}

_ROUTE_SYSTEM = """A person texts an AI software factory from their phone. Each "run" is a team of coding
agents building something in a repository. You decide only what their message is and which run it is
about. You never answer the question or rewrite the message yourself; the factory does that next.

intent:
- run_message: about one run: a question about it (kind "question": where is it, what failed, how much
  has it spent) or guidance for its agents (kind "guidance": do this, change that, stop, redo).
- permission: they are granting or denying one of the pending permission requests listed. Give its
  number (like "P3") and the decision.
- launch: they want a NEW run started. Fill launch with what they gave: link (a GitHub issue, pull request
  or repository URL), repoPath (a folder on the factory's machine), description (what to build, in their
  words), continueFrom (the id of a finished run to build on, when they say to continue or follow up on
  one), ceilingUsd (a spend limit only if they gave one). Leave what they did not give empty. Never
  invent a path, a link or a request.
- runs: they want the list of runs.
- follow / unfollow: start or stop getting this run's notices.
- none: a greeting, thanks, or something the factory does not do. Put one short sentence in reply.

run: the id of the run it is about, copied from the list, or "" when you cannot tell. Use the thread and
"current" only when the message plainly continues that conversation. Set runNamed true only when the
message itself identifies the run (its name, repository, id, or what it is building), or directly
answers a message about that run in the thread. Set stopsWork true when the message would stop, halt,
cancel, terminate or redo work. When several runs are active and the message does not say which, leave
run "" rather than guess."""


class Channel:
    def __init__(self, cfg: dict, *, blackboard_dir: str | None = None, twilio=None, client=None, router=None,
                 opener=None, server_url: str | None = None, clock=time.time, pool=None):
        self.cfg, self.twilio = cfg, twilio or Twilio(cfg)
        self.board, self.client, self.router = blackboard_dir, client, router
        self.opener, self.server_url, self.now, self.pool = opener, server_url, clock, pool
        self.outbox = Outbox()
        self.last_poll: float | None = None
        self.error = ""
        self._lock = threading.Lock()
        self._queues: dict[str, deque] = {}
        self._busy: set[str] = set()
        self._rows: dict[str, dict] = {}
        self._strangers: set[str] = set()
        _console().board_mod._use_board_dir(blackboard_dir)
        facts = self._messages()
        enabled = [f for f in facts if f["data"].get("phase") == "enabled"]
        if not enabled:
            # Nothing sent before the channel was first switched on is ever acted on.
            self._post(MESSAGE_KIND, "console", {"phase": "enabled"})
            enabled = [{"ts": self.now()}]
        self.enabled_at = float(enabled[0]["ts"])
        received = [f["data"] for f in facts if f["data"].get("phase") == "received"]
        self._seen = {str(d.get("sid")) for d in received}
        self._newest = max([self.enabled_at, *[float(d.get("at") or 0) for d in received]])

    # ── facts ──
    def _post(self, kind: str, author: str, data: dict) -> None:
        bb.post_fact(RUN, author, kind, data)

    def _messages(self) -> list[dict]:
        return bb.read_facts(RUN, kind=MESSAGE_KIND)

    def _of(self, person: str, phase: str) -> list[dict]:
        return [f for f in self._messages() if f["data"].get("phase") == phase and f["data"].get("person") == person]

    # ── receiving ──
    def poll(self) -> None:
        for m in self.twilio.inbound(self._newest):
            if m["sid"] in self._seen:
                continue
            self._seen.add(m["sid"])
            self._newest = max(self._newest, m["at"])
            if m["at"] >= self.enabled_at:
                self.receive(m)
        self.last_poll = self.now()

    def receive(self, m: dict) -> None:
        actor = actors.by_phone(m["from"])
        if not actor:
            if m["from"] not in self._strangers:  # no reply and no model call for a number nobody registered
                self._strangers.add(m["from"])
                print(f"[whatsapp] ignoring {m['from']}: not a registered person's phone "
                      "(make console-actor EMAIL=… PHONE=…)", file=sys.stderr)
            return
        phone, text = f"+{actors.phone_key(m['from'])}", str(m.get("body") or "").strip()
        # Recorded before it is acted on: a failure or a restart can then never run it a second time.
        self._post(MESSAGE_KIND, actor["author"], {"phase": "received", "sid": m["sid"], "phone": phone,
                                                   "person": actor["email"], "text": text, "at": m["at"]})
        self._enqueue(actor["email"], lambda: self._handle(actor, phone, m, text))

    def _enqueue(self, person: str, job) -> None:
        """One message in flight per person, in the order sent; different people in parallel."""
        if self.pool is None:
            job()
            return
        with self._lock:
            self._queues.setdefault(person, deque()).append(job)
            if person in self._busy:
                return
            self._busy.add(person)
        self.pool.submit(self._drain, person)

    def _drain(self, person: str) -> None:
        while True:
            with self._lock:
                queue = self._queues.get(person)
                if not queue:
                    self._busy.discard(person)
                    return
                job = queue.popleft()
            try:
                job()
            except Exception as e:  # noqa: BLE001 - one message must not end the person's queue
                print(f"[whatsapp] a message from {person} was not handled: {type(e).__name__}: {e}", file=sys.stderr)

    def _handle(self, actor: dict, phone: str, m: dict, text: str) -> None:
        person = actor["email"]
        try:
            if self.cfg.get("joinText") and _plain(text) == _plain(self.cfg["joinText"]):
                out = {"did": "join"}  # the sandbox's join text is contact, not a request
            elif not text:
                out = {"did": "none", "reply": "I can only read text. Send that as a message."}
            elif self.now() - m["at"] > LATE_SECONDS:
                out = {"did": "late", "reply": f"Your message “{_clip(text)}” reached me "
                       f"{int((self.now() - m['at']) // 60)} minutes after you sent it, so I did not act on it. "
                       "Send it again if you still want it."}
            else:
                out = self._act(actor, text)
        except Exception as e:  # noqa: BLE001 - say what happened; never leave the person without an answer
            out = {"did": "error", "reply": f"Something failed while I was handling that ({type(e).__name__}: "
                   f"{_clip(str(e), 160)}). It may not have been done."}
        self._post(MESSAGE_KIND, actor["author"], {
            "phase": "done", "sid": m["sid"], "phone": phone, "person": person, "did": out["did"],
            "run": out.get("run") or "", **({"pending": out["pending"]} if out.get("pending") else {})})
        if out.get("reply"):
            self.say(phone, out["reply"], person=person, run=out.get("run") or "")
        self.flush(phone)

    def recover(self) -> None:
        """A message received but never finished (the console stopped mid-way) is not run again, because
        part of it may have happened; its sender is told so."""
        facts = self._messages()
        done = {f["data"].get("sid") for f in facts if f["data"].get("phase") == "done"}
        for f in facts:
            d = f["data"]
            if d.get("phase") != "received" or d.get("sid") in done:
                continue
            self._post(MESSAGE_KIND, f.get("author") or "console", {
                "phase": "done", "sid": d.get("sid"), "phone": d.get("phone"), "person": d.get("person"),
                "did": "interrupted", "run": ""})
            self.say(str(d.get("phone")), f"The console restarted while I was handling “{_clip(d.get('text'))}”. "
                     "It may not have been done; send it again if you still want it.", person=str(d.get("person")))

    # ── sending ──
    def say(self, phone: str, text: str, *, person: str, run: str = "", priority: int = Outbox.REPLY) -> None:
        name, text = (self._name(run) if run else ""), plain_marks(text)
        for part in split(f"[{name}] {text}" if name else text):
            self.outbox.put(priority, lambda part=part: self._send(phone, person, run, part))

    def _send(self, phone: str, person: str, run: str, text: str) -> dict:
        got = self.twilio.send(phone, text)
        self._post(MESSAGE_KIND, "console", {"phase": "sent", "phone": phone, "person": person, "run": run, "text": text,
                                             "sid": got.get("sid") or "", **({"error": got["error"]} if not got["ok"] else {})})
        if not got["ok"]:
            print(f"[whatsapp] not sent to {phone}: {got['error']}", file=sys.stderr)
        return got

    def drain(self) -> int:
        """Send everything waiting, now (the sender thread does this one message at a time, paced)."""
        n = 0
        while (job := self.outbox.take(wait=False)) is not None:
            job()
            n += 1
        return n

    # ── runs ──
    def _runs(self) -> tuple[list[dict], str]:
        """Top-level runs, newest first, and why not when Conductor cannot be reached."""
        listed = _console().list_swarm_runs(opener=self.opener, server_url=self.server_url)
        if listed.get("error"):
            return [], str(listed["error"])
        rows = [r for r in listed.get("items") or [] if r.get("id") and not r.get("parent")]
        self._rows.update({str(r["id"]): r for r in rows})
        return rows, ""

    def _row(self, run: str) -> dict:
        """One run, read by id: a long run can be older than the newest runs the list returns."""
        console = _console()
        status, wf = console._conductor("GET", f"/workflow/{run}?includeTasks=false", opener=self.opener,
                                        server_url=self.server_url)
        if status == 200 and isinstance(wf, dict) and wf.get("workflowId"):
            self._rows[run] = console._run_row(wf, opener=self.opener, server_url=self.server_url)
        return self._rows.get(run) or {"id": run, "status": "", "title": run}

    def _name(self, run: str) -> str:
        """What a run is called in a message: its repository (or the first words asked for) and four
        characters of its id, e.g. ``gcp-deployment 83d2``."""
        row = self._rows.get(run) or {}
        words = str(row.get("repoName") or "") or "-".join(re.findall(r"[a-z0-9]+", str(row.get("title") or "").lower())[:3])
        return f"{words[:28]} {run[:4]}".strip()

    def _by_text(self) -> dict[str, list]:
        """(when, who, following?) by run, from what people did by text: steered, followed, started, unfollowed."""
        out: dict[str, list] = {}
        for f in self._messages():
            d = f["data"]
            if d.get("phase") == "done" and d.get("run") and d.get("did") in ("steer", "follow", "launch", "unfollow"):
                out.setdefault(str(d["run"]), []).append((float(f.get("ts") or 0), str(d.get("person")), d["did"] != "unfollow"))
        return out

    def _followers(self, run: str, by_text: dict | None = None) -> dict[str, float]:
        """Only the starter can receive proactive notices; the starter can mute and resume them."""
        by_text = self._by_text() if by_text is None else by_text
        launch = actors.launch_record(run)
        if not str(launch.get("author") or "").startswith("human:"):
            return {}
        owner = launch["author"][6:]
        events = [(float(launch["ts"]), owner, True)] + [event for event in by_text.get(run, []) if event[1] == owner]
        out: dict[str, float] = {}
        for ts, who, on in sorted(events):
            if not on:
                out.pop(who, None)
            elif who:
                out.setdefault(who, ts)
        return out

    def _current(self, person: str) -> str:
        """The run this person's thread was last about: their last message that concerned one, or the
        last notice sent to them."""
        last = [(float(f.get("ts") or 0), str(f["data"].get("run"))) for f in self._of(person, "done") if f["data"].get("run")]
        last += [(float(f.get("ts") or 0), str(f["data"].get("run"))) for f in bb.read_facts(RUN, kind=NOTICE_KIND)
                 if f["data"].get("phase") == "notice" and f["data"].get("person") == person]
        return max(last)[1] if last else ""

    def _pending(self, person: str) -> dict | None:
        """A question the factory asked this person and is still waiting on: a launch to confirm or a run
        to pick. It is the last thing that happened in their thread, and it lapses."""
        done = self._of(person, "done")
        p = done[-1]["data"].get("pending") if done else None
        return p if p and self.now() - float(p.get("ts") or 0) <= PENDING_SECONDS else None

    # ── acting on a message ──
    def _act(self, actor: dict, text: str) -> dict:
        person, low = actor["email"], _plain(text)
        pending = self._pending(person)
        asked = _DECISION.match(low)
        if asked:  # exact, so no model is asked and no other run can be meant
            return self._decide(actor, int(asked.group(2)), "grant" if asked.group(1) in GRANT else "deny",
                                add_usd=asked.group(3))
        if pending and pending.get("what") == "launch" and low in YES | NO:
            return self._launch(actor, pending) if low in YES else {"did": "none", "reply": "Not started."}
        if pending and pending.get("what") == "pick" and low.isdigit():
            if not 1 <= int(low) <= len(pending["runs"]):
                return {"did": "none", "reply": f"Pick a number from 1 to {len(pending['runs'])}.", "pending": pending}
            run = pending["runs"][int(low) - 1]
            if pending.get("text"):
                return self._for_run(actor, pending["text"], run, pending.get("kind") or "", pending.get("intent") or "")
            return {"did": "none", "run": run, "reply": "Now talking about this run."}
        if low in YES | NO:
            return {"did": "none", "reply": "Nothing is waiting for a yes or a no from you."}
        return self._route(actor, text)

    def _route(self, actor: dict, text: str) -> dict:
        person = actor["email"]
        rows, error = self._runs()
        if error:
            return {"did": "none", "reply": f"I cannot reach Conductor right now, so nothing was done ({_clip(error, 200)})."}
        by_text = self._by_text()
        mine = [r for r in rows if person in self._followers(str(r["id"]), by_text)]
        others = [r for r in rows if r not in mine and r.get("status") == "RUNNING"]
        cands = [*mine[:12], *others[:12]]
        by_short = {str(r["id"])[:8]: str(r["id"]) for r in cands}
        current, waiting = self._current(person), self._permission_notices(person, open_only=True)
        ctx = {
            "runs": [{"id": str(r["id"])[:8], "name": self._name(str(r["id"])), "building": r.get("title"),
                      "repository": r.get("repoName"), "status": r.get("status"), "verdict": r.get("verdict") or "",
                      "following": r in mine, "current": str(r["id"]) == current} for r in cands],
            "pendingPermissionRequests": [{"number": f"P{n}", "run": str(d.get("run"))[:8], "asks": d.get("text")}
                                          for n, d in sorted(waiting.items())],
            "thread": self._thread(person),
        }
        try:
            d = self._ask_router(text, ctx, actor['author'])
        except Exception as e:  # noqa: BLE001
            # Not forwarded to a run: without knowing what it is, a stray word would be posted to a team
            # as a standing instruction.
            return {"did": "none", "reply": f"I could not work out what to do with that ({type(e).__name__}), "
                    "so nothing was done. Send it again in a moment."}
        intent, run = str(d.get("intent") or "none"), by_short.get(str(d.get("run") or "")[:8], "")
        if intent == "none":
            return {"did": "none", "reply": str(d.get("reply") or "").strip() or HELP}
        if intent == "runs":
            return self._list(cands, mine, "")
        if intent == "launch":
            return self._propose(actor, d.get("launch") or {}, rows)
        if intent == "permission":
            number = re.sub(r"\D", "", str((d.get("permission") or {}).get("number") or ""))
            decision = str((d.get("permission") or {}).get("decision") or "")
            if not number and len(waiting) == 1:
                number = str(next(iter(waiting)))
            if not number or decision not in ("grant", "deny"):
                which = ", ".join(f"P{n}" for n in sorted(waiting)) or "none are waiting for you"
                return {"did": "none", "reply": f"Say which request and what to do, like “grant P{next(iter(sorted(waiting)), 1)}”. Waiting: {which}."}
            return self._decide(actor, int(number), decision)
        active = [r for r in cands if r.get("status") == "RUNNING"]
        if run and d.get("stopsWork") and not d.get("runNamed") and len(active) > 1:
            run = ""  # never stop a guessed run
        if not run and len(cands) == 1:
            run = str(cands[0]["id"])
        if not run:
            if not cands:
                return {"did": "none", "reply": "There is no run to take that to. Tell me a repository and what to build to start one."}
            return self._list(cands, mine, text, kind=str(d.get("kind") or ""), intent=intent)
        return self._for_run(actor, text, run, str(d.get("kind") or ""), intent)

    def _ask_router(self, text: str, ctx: dict, author: str) -> dict:
        if self.router:
            return self.router(text, ctx)
        return _steer().structured(
            _ROUTE_SYSTEM, _ROUTE_SCHEMA,
            f"Runs and thread:\n{json.dumps(ctx, default=str)}\n\n<message>\n{text}\n</message>", self.client, author=author)

    def _thread(self, person: str) -> list[dict]:
        facts = [f for f in self._messages() if f["data"].get("person") == person
                 and f["data"].get("phase") in ("received", "sent")]
        return [{"from": "them" if f["data"]["phase"] == "received" else "factory", "text": _clip(f["data"].get("text"), 240),
                 **({"run": str(f["data"]["run"])[:8]} if f["data"].get("run") else {})} for f in facts[-6:]]

    def _list(self, cands: list, mine: list, text: str, *, kind: str = "", intent: str = "") -> dict:
        lines = [f"{i}. {self._name(str(r['id']))}: {str(r.get('verdict') or r.get('status') or '').lower()}"
                 f"{', following' if r in mine else ''} — {_clip(r.get('title'), 70)}" for i, r in enumerate(cands, 1)]
        if not lines:
            return {"did": "none", "reply": "No runs yet. Tell me a repository and what to build to start one."}
        head = "Which run is that about? Reply with its number; nothing has been done yet." if text else "Runs:"
        return {"did": "none", "reply": head + "\n" + "\n".join(lines),
                "pending": {"what": "pick", "ts": self.now(), "runs": [str(r["id"]) for r in cands],
                            "text": text, "kind": kind, "intent": intent}}

    def _for_run(self, actor: dict, text: str, run: str, kind: str, intent: str) -> dict:
        if not actors.can_change(actor['author'], run):
            return {'did': 'none', 'run': run, 'reply': 'This run is read-only. Notifications are only for runs you started.'}
        if intent in ("follow", "unfollow"):
            self._row(run)
            if actors.launch_record(run).get("author") != actor["author"]:
                return {"did": "none", "run": run, "reply": "Notifications are only for runs you started."}
            return {"did": intent, "run": run, "reply": "You will hear when it finishes, escalates or needs a permission."
                    if intent == "follow" else "You will not get this run's notices any more."}
        row = self._row(run)
        ended = str(row.get("status")) in TERMINAL
        if ended and kind != "question":
            # Nobody reads a finished run's board, so guidance posted there would be lost without a word.
            return {"did": "none", "run": run, "reply": f"That run has ended ({str(row.get('verdict') or row.get('status')).lower()}), "
                    "so nothing was posted. To build on it, tell me what to do next and I will start a follow-up run from it."}
        if kind == "question":
            got = _state_mod().ask(run, text, blackboard_dir=self.board, client=self.client)
            return {"did": "ask", "run": run, "reply": got.get("answer") or f"I could not answer that ({got.get('error') or 'no answer'})."}
        steer = _steer()
        res = steer.send(run, text, author=actor["author"], blackboard_dir=self.board, client=self.client)
        steered = any(a.get("ok") and not a.get("duplicate") for a in res.get("actions") or [])
        return {"did": "steer" if steered else "ask", "run": run, "reply": res.get("answer") or steer.describe(res)}

    def _propose(self, actor: dict, asked: dict, rows: list) -> dict:
        """What would be started, said back to the person; it starts on their "yes". A run spends up to
        its ceiling and a text is free-form, so this is the one place a message is confirmed."""
        console = _console()
        import catalog
        values = {k: str(asked.get(k) or "").strip() for k in ("link", "repoPath", "description")}
        prior = next((str(r["id"]) for r in rows if str(asked.get("continueFrom") or "").strip()
                      and str(r["id"]).startswith(str(asked["continueFrom"]).strip()[:8])), "")
        if prior and str(self._row(prior).get("status")) not in TERMINAL:
            return {"did": "none", "run": prior, "reply": "That run is still going. Tell me what to change and its agents will get it."}
        if prior:
            # The launch form's own rule needs a repository; the follow-up then works in a checkout of the
            # finished run's branch (``app.prepare_continuation``).
            values = {"description": values["description"], "repoPath": str(self._row(prior).get("repo") or "")}
            if not values["description"]:
                return {"did": "none", "run": prior, "reply": "Tell me what the follow-up run should do."}
        else:
            if not values["link"] and not values["repoPath"]:
                return {"did": "none", "reply": "To start a run I need the repository: a GitHub link, or a folder on the "
                        "factory's machine (like ~/code/app), and what to build."}
            if not values["link"] and not values["description"]:
                return {"did": "none", "reply": "Tell me what to build in that repository."}
            values = catalog.normalize_local_paths({k: v for k, v in values.items() if v})
            if values.get("repoPath") and not os.path.isdir(str(values["repoPath"])):
                return {"did": "none", "reply": f"{values['repoPath']} is not a folder on the factory's machine."}
        default = next(f.form_default for f in catalog.CATALOG[worker_domain.BUILD].fields if f.name == "ceilingUsd")
        try:
            ceiling = float(re.sub(r"[^0-9.]", "", str(asked.get("ceilingUsd") or "")) or default)
        except ValueError:
            ceiling = float(default)
        values["ceilingUsd"] = ceiling
        where = (f"Follow-up to {self._name(prior)}" if prior else values.get("link") or values.get("repoPath"))
        return {"did": "none", "reply": f"Start this run?\n• {where}\n• {_clip(values.get('description') or 'as the link describes', 400)}\n"
                f"• Spend ceiling ${ceiling:g}\nReply yes to start it, no to drop it.",
                "pending": {"what": "launch", "ts": self.now(), "values": values, "continueFrom": prior}}

    def _launch(self, actor: dict, pending: dict) -> dict:
        if pending.get('continueFrom') and not actors.can_change(actor['author'], pending['continueFrom']):
            return {'did': 'none', 'reply': 'That run is read-only.'}
        res = _console().launch({"workflow": worker_domain.BUILD, "values": dict(pending.get("values") or {}),
                                 **({"continueFrom": pending["continueFrom"]} if pending.get("continueFrom") else {})},
                                author=actor["author"], opener=self.opener, server_url=self.server_url)
        if not res.get("ok"):
            return {"did": "none", "reply": f"Not started: {res.get('error')}"}
        run = str(res["run"])
        self._row(run)
        return {"did": "launch", "run": run, "reply": "Started. I will tell you when it finishes, escalates or needs a permission."}

    def _decide(self, actor: dict, number: int, decision: str, add_usd=None) -> dict:
        note = self._permission_notices(actor["email"]).get(number)
        if not note:
            return {"did": "none", "reply": f"I have not sent you a request P{number}."}
        run, rid = str(note["run"]), str(note["request"])
        if not actors.can_change(actor['author'], run):
            return {'did': 'none', 'reply': 'That run is read-only.'}
        res = _console().decide_permission({"run": run, "id": rid, "decision": decision, "scope": "run",
                                            **({"addUsd": add_usd} if add_usd else {})},
                                           author=actor["author"], blackboard_dir=self.board)
        if not res.get("ok"):
            made = permissions.decisions(run).get(rid)
            if made:
                return {"did": "none", "run": run, "reply": f"P{number} was already {_decided(made)}."}
            return {"did": "none", "run": run, "reply": f"P{number} was not decided: {res.get('error')}"}
        return {"did": "decide", "run": run, "reply": f"P{number} {'granted' if decision == 'grant' else 'denied'} for this run."}

    # ── notices ──
    def _notice_facts(self) -> tuple[dict, dict, set, set]:
        """(notices by id, latest delivery by (notice id, phone), runs being watched, runs finished with)."""
        notes, deliveries, watched, closed = {}, {}, set(), set()
        for f in bb.read_facts(RUN, kind=NOTICE_KIND):
            d = f["data"]
            if d.get("phase") == "notice":
                notes[d["nid"]] = {**d, "ts": f.get("ts")}
            elif d.get("phase") == "delivery":
                deliveries[(d["nid"], d["phone"])] = d
            elif d.get("phase") == "watch":
                watched.add(d["run"])
            elif d.get("phase") == "closed":
                closed.add(d["run"])
        return notes, deliveries, watched, closed

    def _permission_notices(self, person: str, *, open_only: bool = False) -> dict[int, dict]:
        """The permission requests this person was told about, by the number they were given."""
        out = {int(d["number"]): d for d in self._notice_facts()[0].values()
               if d.get("person") == person and d.get("number")}
        if open_only:
            out = {n: d for n, d in out.items() if str(d["request"]) not in permissions.decisions(str(d["run"]))}
        return out

    def notices(self) -> None:
        """Tell each run's followers what happened to it: it ended, it escalated, it needs a permission.
        Once per person, and only what happened after they began following."""
        rows, error = self._runs()
        people = actors.phones()
        if error or not people:
            return  # they wait while Conductor is unreachable; an incoming text is still answered
        notes, deliveries, watched, closed = self._notice_facts()
        by_id, by_text = {str(r["id"]): r for r in rows}, self._by_text()
        for run, row in by_id.items():
            recent = row.get("status") == "RUNNING" or self.now() - _epoch(row.get("endTime")) < 3600
            if recent and run not in watched and run not in closed and set(self._followers(run, by_text)) & set(people):
                # Remembered as a fact: a long run can fall out of the newest runs the list returns.
                self._post(NOTICE_KIND, "console", {"phase": "watch", "run": run})
                watched.add(run)
        for run in sorted(watched - closed):
            row = by_id.get(run) or self._row(run)
            followers = {who: since for who, since in self._followers(run, by_text).items() if who in people}
            status = str(row.get("status"))
            for f in bb.read_facts(run, kind=team_board.EXCEPTION_KIND):
                d = f.get("data") or {}
                if not d.get("resolved"):
                    self._tell(notes, run, f"esc:{d.get('item')}:{d.get('kind')}", followers, float(f.get("ts") or 0),
                               f"Escalation on {d.get('item') or 'the run'} ({d.get('kind')}): {_clip(d.get('detail'), 500)}", people)
            if status in TERMINAL:
                self._tell(notes, run, "end", followers, _epoch(row.get("endTime")) or self.now(), self._ending(run, row), people)
                self._post(NOTICE_KIND, "console", {"phase": "closed", "run": run})
        for run, row in by_id.items():
            if row.get("status") != "RUNNING":
                continue
            followers = {who: since for who, since in self._followers(run, by_text).items() if who in people}
            for req in permissions.pending(run):
                said = (f"Needs budget ({req['target']}). {_clip(req.get('why'), 300)} Reply with the dollars to add, "
                        + (f"like “grant P{{n}} {int(float(req['needUsd']))}”." if req.get("needUsd") else "like “grant P{n} 40”.")
                        if req.get("kind") == "budget" else
                        f"{req.get('by') or 'An agent'} asks for {req['kind']} access to {req['target']}"
                        + (f": {_clip(req.get('why'), 300)}" if req.get("why") else "") + ".")
                self._tell(notes, run, f"perm:{req['id']}", followers, self.now(), said, people, request=req["id"])
        self._tell_decided(notes, deliveries, people)
        self._confirm(deliveries)

    def _ending(self, run: str, row: dict) -> str:
        try:
            line = _state_mod().summarize(_state_mod().snapshot(run, blackboard_dir=self.board, opener=self.opener,
                                                              server_url=self.server_url))
        except Exception:  # noqa: BLE001 - the status alone is still worth sending
            spend = row.get("spendUsd")
            line = f"{row.get('status')}" + (f", spent ${float(spend):.2f}" if spend is not None else "")
        return f"Ended: {str(row.get('verdict') or row.get('status')).lower()}. {line}"

    def _tell(self, notes: dict, run: str, key: str, to: dict, when: float, text: str, people: dict,
              request: str = "") -> None:
        for person, since in to.items():
            nid = f"{run}|{key}|{person}"
            if nid in notes or when < since:
                continue
            number = 1 + max([int(d["number"]) for d in notes.values() if d.get("person") == person and d.get("number")],
                             default=0) if request else 0
            line = ((f"P{number}: {text.replace('{n}', str(number))} Or “deny P{number}” to hand over now."
                     if "{n}" in text else f"P{number}: {text} Reply “grant P{number}” or “deny P{number}”.")
                    if request else text)
            note = {"phase": "notice", "nid": nid, "run": run, "key": key, "person": person, "text": line,
                    **({"number": number, "request": request} if request else {})}
            self._post(NOTICE_KIND, "console", note)
            notes[nid] = note
            for phone in people.get(person) or []:
                self._deliver(note, phone)

    def _tell_decided(self, notes: dict, deliveries: dict, people: dict) -> None:
        """Whoever was told of a request and did not decide it hears who did."""
        for d in list(notes.values()):
            if not d.get("request") or f"{d['run']}|decided:{d['request']}|{d['person']}" in notes:
                continue
            made = permissions.decisions(str(d["run"])).get(str(d["request"]))
            reached = any(v.get("state") in ("sent", "delivered") for (nid, _), v in deliveries.items() if nid == d["nid"])
            if made and reached and d["person"] in self._followers(d["run"]) and made.get("by") != f"human:{d['person']}":
                self._tell(notes, str(d["run"]), f"decided:{d['request']}", {d["person"]: 0.0}, self.now(),
                           f"P{d['number']} was {_decided(made)}.", people)

    def _window_open(self, phone: str) -> bool:
        last = max([float(f["data"].get("at") or 0) for f in self._messages()
                    if f["data"].get("phase") == "received" and f["data"].get("phone") == phone], default=0.0)
        return self.now() - last < WINDOW_SECONDS

    def _deliver(self, note: dict, phone: str) -> None:
        """Free text while the phone's 24-hour window is open; through the approved template when one is
        configured; otherwise held until that phone next writes."""
        is_open = self._window_open(phone)
        template = "" if is_open else self.cfg.get("templateSid") or ""
        if not is_open and not template:
            self._post(NOTICE_KIND, "console", {"phase": "delivery", "nid": note["nid"], "phone": phone, "state": "held",
                                                "why": "outside the 24-hour window and no template"})
            return
        body = f"[{self._name(note['run'])}] {note['text']}"
        self.outbox.put(Outbox.NOTICE, lambda: self._send_notice([note], phone, body, template))

    def _send_notice(self, notes: list, phone: str, body: str, template: str = "") -> None:
        # A template variable is one line: WhatsApp refuses a newline or a run of spaces in one.
        got = (self.twilio.send(phone, template=template, line=_clip(body, 600)) if template
               else self.twilio.send(phone, split(body)[0]))
        for note in notes:
            self._post(NOTICE_KIND, "console", {"phase": "delivery", "nid": note["nid"], "phone": phone,
                                                "state": "sent" if got["ok"] else "held", "sid": got.get("sid") or "",
                                                **({"why": got["error"]} if not got["ok"] else {})})

    def _confirm(self, deliveries: dict) -> None:
        """Twilio accepts a message and reports its fate later: one that failed (the window had closed,
        the sandbox join had lapsed) goes back to held."""
        for (nid, phone), d in deliveries.items():
            if d.get("state") != "sent" or not d.get("sid"):
                continue
            status, code = self.twilio.state(d["sid"])
            if status in ("failed", "undelivered"):
                self._post(NOTICE_KIND, "console", {"phase": "delivery", "nid": nid, "phone": phone, "state": "held",
                                                    "why": f"Twilio reports {status} {code}".strip()})
            elif status in ("sent", "delivered", "read"):
                self._post(NOTICE_KIND, "console", {"phase": "delivery", "nid": nid, "phone": phone, "state": "delivered"})

    def flush(self, phone: str) -> None:
        """The phone wrote, so its window is open: what was held goes out now, as one current message
        per run. A request decided meanwhile is dropped; a run that ended is told as ended."""
        notes, deliveries, _, _ = self._notice_facts()
        held: dict[str, list] = {}
        for (nid, to), d in deliveries.items():
            if to == phone and d.get("state") == "held" and nid in notes:
                held.setdefault(notes[nid]["run"], []).append(notes[nid])
        for run, items in held.items():
            keep = []
            audience = self._followers(run)
            for n in items:
                if n["person"] not in audience or (n.get("request") and str(n["request"]) in permissions.decisions(run)):
                    self._post(NOTICE_KIND, "console", {"phase": "delivery", "nid": n["nid"], "phone": phone, "state": "dropped"})
                else:
                    keep.append(n)
            ended = [n for n in keep if n["key"] == "end"]
            escalations = [n for n in keep if n["key"].startswith("esc:")]
            lines = [n["text"] for n in keep if n.get("request") or n["key"].startswith("decided:")]
            if ended:
                lines.insert(0, ended[-1]["text"])
            elif len(escalations) == 1:
                lines.insert(0, escalations[0]["text"])
            elif escalations:
                lines.insert(0, f"{len(escalations)} escalations while you were away; the latest: {escalations[-1]['text']}")
            if keep:
                # Marked as on its way before it is queued: the phone's next message, a moment later, finds
                # nothing held and so cannot send the same notices twice.
                for n in keep:
                    self._post(NOTICE_KIND, "console", {"phase": "delivery", "nid": n["nid"], "phone": phone, "state": "queued"})
                body = f"[{self._name(run)}] " + "\n".join(lines)
                self.outbox.put(Outbox.NOTICE, lambda keep=keep, body=body: self._send_notice(keep, phone, body))

    # ── running ──
    def run_in_background(self) -> None:
        threading.Thread(target=self._sender, name="whatsapp-sender", daemon=True).start()
        threading.Thread(target=self._loop, name="whatsapp-poll", daemon=True).start()

    def _sender(self) -> None:
        while True:
            job = self.outbox.take()
            try:
                job()
            except Exception as e:  # noqa: BLE001
                print(f"[whatsapp] a message was not sent: {type(e).__name__}: {e}", file=sys.stderr)
            time.sleep(float(self.cfg.get("sendEverySeconds") or 3))  # the sender's pace, not a deadline

    def _loop(self) -> None:
        self._guarded(self.recover)
        next_notices = 0.0
        while True:
            self._guarded(self.poll)
            if self.now() >= next_notices:
                self._guarded(self.notices)
                next_notices = self.now() + NOTICE_SECONDS
            time.sleep(POLL_SECONDS)

    def _guarded(self, step) -> None:
        try:
            step()
            self.error = ""
        except Exception as e:  # noqa: BLE001 - one failed pass must not end the channel
            self.error = f"{step.__name__}: {type(e).__name__}: {_clip(str(e), 200)}"
            print(f"[whatsapp] {self.error}", file=sys.stderr)


def _decided(made: dict) -> str:
    by = str(made.get("by") or "")
    who = actors.name_of(by[6:]) if by.startswith("human:") else by or "someone"
    said = {"grant": "granted", "noted": "noted"}.get(str(made.get("decision")), "denied")
    return f"{said} by {who}"


# ─────────────────────────────── one channel per process ──────────────────────
_CHANNEL: Channel | None = None
_STARTING = threading.Lock()


def start(blackboard_dir: str | None = None) -> str:
    """Start the channel once and say, in one line, whether it is on."""
    global _CHANNEL
    with _STARTING:
        if _CHANNEL is None:
            cfg, why = config()
            if not cfg:
                return why
            from concurrent.futures import ThreadPoolExecutor
            _CHANNEL = Channel(cfg, blackboard_dir=blackboard_dir,
                               pool=ThreadPoolExecutor(max_workers=8, thread_name_prefix="whatsapp"))
            _CHANNEL.run_in_background()
        return f"on, as {_CHANNEL.cfg['from']}"


def status() -> dict:
    """For the Settings page: on or off and why, and when the last poll finished. No token, no phones."""
    ch = _CHANNEL
    if ch is None:
        return {"on": False, "detail": config()[1] or "not started; restart the console"}
    return {"on": True, "sender": ch.cfg["from"], "lastPoll": ch.last_poll, "inFlight": len(ch._busy),
            "detail": ch.error or "on"}
