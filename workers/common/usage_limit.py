"""A backend's usage limit is a wait, never a failure.

Product run d1e8ce43 FAILED at its round review: the Claude session answered "You've hit your org's monthly spend
limit · … your 5-hour limit resets 10:50pm (America/Los_Angeles)". The task's three retries came 10, 20 and 40 s
apart, all inside the same limit, and the run ended with $78 of its budget left and the limit lifting 23 minutes
later. A run can never fail (rule #1): a step that hits a usage limit hands its task back to Conductor still in
progress, to be delivered again every ``RETRY_SECONDS`` until the limit lifts (``callbackAfterSeconds``: when to poll
again, not a deadline).
It uses none of the task's retries, and the run carries on.
"""
from __future__ import annotations

import datetime as dt
import re

# What the backends say when an account, an organisation or a key is out of its allowance. Claude: "You've hit your
# org's monthly spend limit", "5-hour limit reached", "usage limit"; Codex: "You've hit your usage limit"; Gemini and
# the APIs: "quota exceeded", "RESOURCE_EXHAUSTED", "rate_limit_error".
_LIMITED = re.compile(r"(hit your [\w' -]{0,40}limit|usage limit|spend(?:ing)? limit|(?:5|five)-hour limit|weekly limit|"
                      r"quota (?:exceeded|exhausted)|resource_exhausted|rate_limit_error|rate limit(?:ed| reached| exceeded)|"
                      r"too many requests)", re.I)
_RESETS_AT = re.compile(r"(?:resets?|try again)(?: at)? (\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?(?:\s*\(([A-Za-z_]+/[A-Za-z_]+)\))?",
                        re.I)
_RESETS_IN = re.compile(r"(?:resets?|try again) in ((?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b[\s,]*(?:and\s*)?)+)",
                        re.I)
_UNIT = {"d": 86400, "h": 3600, "m": 60, "s": 1}
# When the message names no time: look again this often.
RECHECK_SECONDS = 15 * 60
# How often a step waiting out a usage limit tries again, whatever reset the message names. The stated reset is the
# latest the limit lifts, not the earliest: an org's spend limit is raised or credits are added at any moment, and a
# step told to wait for "resets 5:10am" sat out 4 hours after that (task 92db1a99, run f529c673). A refused session
# costs nothing; the reset time stays on the board for people to read.
RETRY_SECONDS = 30
# After the stated reset, a little later: the limit lifts on the provider's clock, not ours.
AFTER_RESET_SECONDS = 60
# A reset time of day this recently past has just happened, not tomorrow's.
JUST_PASSED = dt.timedelta(hours=2)


def limited(message: str) -> bool:
    return bool(_LIMITED.search(str(message or "")))


def reset_after(message: str, now: dt.datetime | None = None) -> tuple[int, str]:
    """(seconds to wait, when as ISO time or "") for a usage-limit ``message``."""
    text = str(message or "")
    now = now or dt.datetime.now(dt.timezone.utc)
    epoch = re.search(r"limit reached\|(\d{10})\b", text)  # the Claude CLI's own form: the reset as Unix seconds
    if epoch:
        at = dt.datetime.fromtimestamp(int(epoch.group(1)), dt.timezone.utc)
        if at > now:
            return int((at - now).total_seconds()) + AFTER_RESET_SECONDS, at.isoformat(timespec="minutes")
    rel = _RESETS_IN.search(text)
    if rel:
        secs = sum(int(n) * _UNIT[u[0].lower()] for n, u in re.findall(r"(\d+)\s*([a-zA-Z]+)", rel.group(1)))
        if secs > 0:
            at = now + dt.timedelta(seconds=secs)
            return secs + AFTER_RESET_SECONDS, at.isoformat(timespec="minutes")
    m = _RESETS_AT.search(text)
    if m and (m.group(3) or m.group(2)):
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        meridiem = (m.group(3) or "").lower().replace(".", "")
        if meridiem == "pm" and hour < 12:
            hour += 12
        if meridiem == "am" and hour == 12:
            hour = 0
        tz = dt.timezone.utc
        if m.group(4):
            try:
                from zoneinfo import ZoneInfo
                tz = ZoneInfo(m.group(4))
            except Exception:  # noqa: BLE001 - an unknown zone: this machine's own
                tz = dt.datetime.now().astimezone().tzinfo
        else:
            tz = dt.datetime.now().astimezone().tzinfo
        if 0 <= hour < 24 and 0 <= minute < 60:
            local = now.astimezone(tz)
            at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if at <= local and local - at <= JUST_PASSED:
                # The stated time has just gone by (the message was read late, or the provider lifts it late): the
                # limit is lifting now. Read as tomorrow's time, it was a 24-hour wait.
                return AFTER_RESET_SECONDS, at.isoformat(timespec="minutes")
            if at <= local:
                at += dt.timedelta(days=1)
            return int((at - local).total_seconds()) + AFTER_RESET_SECONDS, at.isoformat(timespec="minutes")
    return RECHECK_SECONDS, ""
