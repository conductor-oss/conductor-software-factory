"""A backend's usage limit is a wait, never a failure (common/usage_limit.py)."""
from __future__ import annotations

import datetime as dt

from common import usage_limit as U

# What product run d1e8ce43's round review was answered, the step that ended the run FAILED.
CLAUDE = ("coding_agent: Exception: Claude Code returned an error result: success — You've hit your org's monthly spend "
          "limit · run /usage-credits to raise it, or visit https://claude.ai/admin-settings/usage · your 5-hour limit "
          "resets 10:50pm (America/Los_Angeles)")
AT = lambda hhmm: dt.datetime.fromisoformat(f"2026-11-21T{hhmm}:00-08:00")  # noqa: E731


def test_a_usage_limit_waits_until_it_resets_and_an_ordinary_failure_does_not():
    assert U.limited(CLAUDE)
    assert U.reset_after(CLAUDE, AT("22:39"))[0] == 11 * 60 + U.AFTER_RESET_SECONDS
    assert U.limited("You've hit your usage limit. Try again in 3 hours 20 minutes.")
    assert U.reset_after("usage limit: try again in 3 hours 20 minutes", AT("10:00"))[0] == 12000 + U.AFTER_RESET_SECONDS
    assert U.limited("429 RESOURCE_EXHAUSTED: quota exceeded") and U.reset_after("quota exceeded")[0] == U.RECHECK_SECONDS
    assert not U.limited("the check failed: expected 200, got 500")


def test_a_reset_time_just_gone_by_is_now_not_tomorrow():
    # Read four minutes after 10:50pm, the reset was a day away: the run would have waited 24 hours.
    assert U.reset_after(CLAUDE, AT("22:54"))[0] == U.AFTER_RESET_SECONDS
