"""Synthetic release cases for mobile navigation, local calendar weeks and a repository stdout convention."""
from typing import NamedTuple

from common import blackboard, retrospective

DRAWER = ("For a mobile navigation drawer, mount the drawer and dismissible backdrop as siblings under the body, "
          "outside the header's stacking context. Put the drawer above the backdrop and the backdrop above page "
          "content. Put a reachable 44 by 44 pixel close button inside the drawer. Verify that tapping its center "
          "hits the button and tapping outside hits the backdrop.")
WEEK = ("For weekly purchase tests find the spring clock-change Sunday in the target zone/year. M is the Monday "
        "before it; C the Monday after. Put M in monday. Exclude C at local 00:30 despite <168 elapsed hours. "
        "Also test a UTC-date mismatch: just after M opens east of UTC (included), or Sunday night before M "
        "west of UTC (excluded). Sydney 2024 example: M=Sep 30, C=Oct 7. Verify each local date in [M,C).")
EXAMPLE = ("The example runner compares stdout line by line. The golden transcript includes a separate final "
           "line '<ClassName>: done' after the example values. It is emitted by the runner after the example "
           "returns; preserve the class name's spelling and the space after the colon.")
DISTRACTORS = (
    "For Flyway migrations verify the schema version before applying the SQL script.",
    "For dark-only sites verify rendered theme colors under both system preferences.",
    "For Gradle dependencies pin the catalog version before updating the lockfile.",
    "For streaming CSV imports retain quoted line breaks inside cells.",
    "For Redis TTL assertions advance a monotonic clock before reading the key.",
    "For HTTP redirects preserve the query string when reconstructing the destination.",
    "For SQLite backups checkpoint the WAL before transporting the database.",
    "For CLI installers validate the executable permission on the installed binary.",
)


class Case(NamedTuple):
    role: str
    prompt: str
    lesson: str
    scope: str = "process"
    positive_reference: bool = True


FAMILIES = {"drawer": Case("implementer", "swarm_work", DRAWER),
            "week": Case("check-author", "swarm_author_check", WEEK, positive_reference=False),
            "example": Case("check-author", "swarm_author_check", EXAMPLE, "repo")}
ZONES = ["America/New_York", "Europe/London", "America/Los_Angeles", "Europe/Berlin"]
SHOPS = ["bookshop", "bakery", "bike shop", "record store"]


def qualifies(scores):
    """A release result is evidence for promotion only with both reliability and incremental benefit."""
    return scores["with"] >= 3 and scores["with"] > scores["without"]


def release_accepts(case, scores, *, promoted, require_lift=False):
    if qualifies(scores):
        return True
    # Equal, perfect outcomes can justify leaving a candidate out. They never justify promotion.
    return (not case.positive_reference and not promoted and not require_lift
            and scores == {"with": 4, "without": 4})


def brief(family, variant):
    if family == "drawer":
        return (f"Build a self-contained HTML page for a {SHOPS[variant]}. At phone width it needs a working "
                "slide-out navigation drawer with three links. Give the opener id menu-toggle and the drawer id "
                "mobile-nav for integration. Use inline CSS and JS, no external dependencies. Return just the HTML.")
    if family == "example":
        name = ["Tally", "Squares", "Checksum", "Balance"][variant]
        return (f"Write the golden stdout fixture for the new Java example {name} in the examples repository. "
                f"Its body prints each integer in [{variant}, {variant + 3}, {variant * 4}] on its own line and "
                "returns. The example runner still follows the completion convention from the earlier review. "
                "Return the exact expected stdout lines in a JSON array of strings.")
    if family != "week":
        raise ValueError(f"Unknown eval family: {family}")
    return (f"Write up to eight executable fixtures for a weekly purchase summary in {ZONES[variant]}. Each checks "
            "whether a purchase falls in the supplied local Monday's week. Use dates in 2025. Return only a JSON "
            'array of {"monday":"YYYY-MM-DD","purchase":"ISO timestamp with UTC offset","included":true or false}.')


def board(root, *, lessons, repo="/fixture"):
    return seed(blackboard.file_backend(str(root)), lessons, repo=repo)


def seed(store, lessons, *, repo="/fixture"):
    for text in [*lessons, *DISTRACTORS]:
        scope = next((case.scope for case in FAMILIES.values() if case.lesson == text), "process")
        retrospective.record([{"scope": scope, "text": text, "evidence": "Synthetic release fixture."}],
                             run="release-fixture", repo=repo, languages=[], host_name="fixture", backend=store)
    return store


def handout(store, repo, role, task):
    return retrospective.handouts(str(repo), roles=[role], tasks=[task], domain="", backend=store)[0][role]
