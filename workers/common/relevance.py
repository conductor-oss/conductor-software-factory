"""Learnings ranked by how relevant each is to one agent's task: Postgres with the ``vector`` extension (pgvector)
and OpenAI ``text-embedding-3-small`` embeddings.

``rank`` orders the learnings a role may be given by the cosine distance between each learning's embedding and its
task's. A learning is embedded the first time a ranking needs it and kept in a side table, ``learning_embeddings``,
keyed by its id (``retrospective.learning_id``) and the model; the learning facts themselves are never touched, so
the files and the Postgres stores keep the same bytes. There is no migration: the table is created on first use.

Ranking is Postgres-only. Where it cannot run (the learnings are on files, the database has no ``vector`` extension,
no ``OPENAI_API_KEY``) ``rank`` answers None and logs once per process what is missing and how to supply it; where a
ranking fails (a request, a statement, a malformed answer) it answers None and logs it every time, naming the run and
roles. Either way the caller ranks by shared task terms locally: the data stays where it is, so this
is not a fallback from Postgres to files. The factory never creates the extension: it is not a trusted
extension, so a superuser installs it once, and the factory's login is not one.

Handed every list whole, no agent in 14 runs cited a learning, and a test writer repeated a threshold mistake its
prompt held word for word (2026-12-07 audit).
"""

from __future__ import annotations

from collections import Counter
import json
import logging
import math
import re
import os

log = logging.getLogger("coding-harness.relevance")

MODEL = "text-embedding-3-small"
DIMENSIONS = 1536
# Withhold distant neighbors even when the eligible pool is smaller than the handout cap.
MIN_COSINE_SIMILARITY = 0.30
KEY_ENV = "OPENAI_API_KEY"
# Texts per embedding request. The API takes at most 2,048 inputs and 300,000 tokens a request; a plan's check
# authors' tasks and a cold board's learnings went in one request, so a large enough plan would be refused whole and
# every agent's learnings left unranked (2026-12-08 review). A hundred checks of a few thousand tokens each stay under.
EMBED_BATCH = 100
URL = "https://api.openai.com/v1/embeddings"
TABLE_SQL = (f"CREATE TABLE IF NOT EXISTS learning_embeddings (id text NOT NULL, model text NOT NULL, "
             f"embedding vector({DIMENSIONS}) NOT NULL, PRIMARY KEY (id, model))")
INSTALL = ("install pgvector on that Postgres server (https://github.com/pgvector/pgvector#installation) and have a "
           "superuser run `CREATE EXTENSION vector;` once in that database")

_warned: set[str] = set()
_tables: set[str] = set()


def _warn(cause: str, detail: str) -> None:
    """One warning per cause per process: every agent's prompt asks, and the answer does not change between them."""
    if cause not in _warned:
        _warned.add(cause)
        log.warning("semantic learning ranking unavailable (%s); using local term ranking instead", detail)


# Common instruction words otherwise match almost every check to advice about writing checks.
_STOP = frozenset("""a about add after all an and any are as at be before build by can check checks code
    each file files for from has have how if in into is it its make must new of on one only or project
    repo request return run runs set should so task test tests that the their them then there these
    this to use uses using verify when where which with work write""".split())


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())
    return {word.removesuffix("s") if len(word) > 4 and not word.endswith("ss") else word
            for word in words if len(word) >= 2 and word not in _STOP and not word.isdigit()}


def _task_terms(task: str) -> set[str]:
    # Items and check assignments are serialized JSON. Matching a field name like "kind" or "file"
    # says nothing about the actual assignment. Keep only the values when that contract is present.
    if task.lstrip().startswith("{"):
        try:
            item = json.loads(task)
        except ValueError:
            pass
        else:
            if isinstance(item, dict):
                task = " ".join(str(v) for v in item.values())
    return _terms(task)


def lexical_orders(learnings: list[dict], tasks: list[str]) -> list[list[dict]]:
    """Rank by shared, distinctive words. Without task evidence an entry uses no prompt space."""
    documents = [_terms(x["text"]) for x in learnings]
    frequency = Counter(word for words in documents for word in words)
    weights = {w: math.log1p(len(documents) / n) for w, n in frequency.items()}
    orders = []
    for task in tasks:
        query = _task_terms(task)
        # One incidental word in a detailed brief ("dependencies" in "no external dependencies")
        # otherwise hands a mobile designer a Gradle rule. A terse request like "CLI" can match once.
        minimum_shared = 2 if len(query) > 4 else 1
        matches = []
        for learning, words in zip(learnings, documents):
            shared = words & query
            if len(shared) >= minimum_shared:
                score = sum(weights[w] ** 2 for w in sorted(shared)) / math.sqrt(len(words))
                matches.append((score, learning))
        orders.append([x for _, x in sorted(matches, key=lambda pair: -pair[0])])
    return orders


def openai_embed(texts: list[str]) -> list[list[float]]:
    """Embeddings of ``texts`` from OpenAI, in order. Runs until the API answers: no deadline (AGENTS.md, Conductor
    Timeout Policy)."""
    import httpx
    r = httpx.post(URL, headers={"Authorization": f"Bearer {os.environ[KEY_ENV]}"},
                   json={"model": MODEL, "input": texts}, timeout=None)
    r.raise_for_status()
    return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]


def embedder():
    """The function that embeds texts, or None when there is no key for it. Tests replace it."""
    return openai_embed if os.environ.get(KEY_ENV, "").strip() else None


def _literal(vector) -> str:
    return "[" + ",".join(f"{float(v):.7g}" for v in vector) + "]"


def _redact(text: str, *secrets: str) -> str:
    """``text`` with each secret it may carry blanked: a connection string (an "invalid dsn" error quotes it whole),
    its password, the API key. The rest is the cause, kept so the warning names what failed (AGENTS.md, Failure
    Terminology Policy)."""
    for secret in sorted({str(s) for s in secrets if s and len(str(s)) >= 4}, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def _secrets(dsn: str) -> list[str]:
    try:
        from psycopg.conninfo import conninfo_to_dict
        password = conninfo_to_dict(dsn).get("password") or ""
    except Exception:  # noqa: BLE001 - a DSN psycopg cannot parse is still blanked whole below
        password = ""
    return [dsn, password, os.environ.get(KEY_ENV, "")]


def rank(learnings: list[dict], task: str, *, backend, context: str = "") -> list[dict] | None:
    """``learnings`` (each with its ``id`` and ``text``), most relevant to ``task`` first; None when they cannot be
    ranked on ``backend`` (the resolved learnings store). Only a store that answers SQL (``query``: the Postgres one)
    can rank. ``context`` names the caller in a warning (the run, the roles)."""
    if not str(task or "").strip():
        return None
    ranked = rank_each(learnings, [task], backend=backend, context=context)
    return ranked[0] if ranked else None


def rank_each(learnings: list[dict], tasks: list[str], *, backend, context: str = "") -> list[list[dict]] | None:
    """``learnings`` ranked for each of ``tasks`` (in order), most relevant first; None when they cannot be ranked.
    One pool, many tasks: the store is asked once whether it can rank and which learnings it has embedded, and every
    task and every learning still missing go in one embedding request. A step that hands each of its 170 check authors
    its learnings made 170 requests, 510 statements and 170 reads of the board, one after another (2026-12-08 review).

    A store that cannot rank (files, no ``vector`` extension, no key) is a setting: it is said once per process, with
    how to supply it. A ranking that fails (the request, a statement, a malformed answer) is said every time, with
    ``context``: each one is a run whose agents used local term ranking."""
    tasks = [str(t or "") for t in tasks]
    if not learnings or not tasks or not all(t.strip() for t in tasks):
        return None
    if not callable(getattr(backend, "query", None)):
        _warn("files", "the learnings are not in Postgres: ranking needs the Postgres store, FACTORY_PG_DSN or "
                       "SWARM_LEARNINGS_PG_DSN")
        return None
    dsn = str(getattr(backend, "dsn", "") or "")
    try:
        if not backend.query("SELECT 1 FROM pg_extension WHERE extname = 'vector'"):
            _warn(f"extension:{dsn}", f"the learnings' database has no `vector` extension: {INSTALL}")
            return None
        embed = embedder()
        if embed is None:
            _warn("key", f"{KEY_ENV} is not set: set it in .env to an OpenAI API key that can call {MODEL}")
            return None
        if dsn not in _tables:
            backend.execute(TABLE_SQL)  # IF NOT EXISTS, under the store's schema lock: two threads may both run it
            _tables.add(dsn)
        by_id = {str(x["id"]): x for x in learnings}
        have = {r[0] for r in backend.query("SELECT id FROM learning_embeddings WHERE model = %s AND id = ANY(%s)",
                                            (MODEL, list(by_id)))}
        missing = [i for i in by_id if i not in have]
        texts = tasks + [str(by_id[i].get("text") or "") for i in missing]
        vectors = [v for start in range(0, len(texts), EMBED_BATCH) for v in embed(texts[start:start + EMBED_BATCH])]
        if len(vectors) != len(texts):
            # Zipped short, the learnings left without an embedding would drop out of the ranking unseen.
            raise ValueError(f"the embedding answer has {len(vectors)} vectors for {len(texts)} texts")
        if missing:  # one statement: all of them are stored, or none
            backend.query("INSERT INTO learning_embeddings (id, model, embedding) SELECT i, %s, e::vector "
                          "FROM unnest(%s::text[], %s::text[]) AS t(i, e) ON CONFLICT DO NOTHING",
                          (MODEL, missing, [_literal(v) for v in vectors[len(tasks):]]))
        # Every task in one statement: a statement per task was 170 round trips for a 170-check plan (2026-12-08
        # review).
        orders: list[list[dict]] = [[] for _ in tasks]
        for n, lid in backend.query(
                # Cast once per task where the vectors are unnested; cast in the ORDER BY, each 1536-dimension text
                # was parsed once per task and learning (2026-12-08 review).
                "SELECT t.n, e.id FROM unnest(%s::text[]::vector[]) WITH ORDINALITY AS t(v, n) "
                "CROSS JOIN learning_embeddings AS e WHERE e.model = %s AND e.id = ANY(%s) "
                "AND (e.embedding <=> t.v) <= %s ORDER BY t.n, e.embedding <=> t.v, e.id",
                ([_literal(v) for v in vectors[:len(tasks)]], MODEL, list(by_id), 1 - MIN_COSINE_SIMILARITY)):
            orders[n - 1].append(by_id[lid])
        return orders
    except Exception as e:  # noqa: BLE001 - any failure (HTTP, SQL, a malformed answer) leaves the prompt built
        # by matching local terms rather than failing the agent's step.
        # Blanked before it is cut: a cut through a secret would leave a part that no longer matches it.
        log.warning("semantic learning ranking unavailable for %s (%d task(s): %r); using local term ranking "
                    "instead. Ranking failed: %s", context or "an agent", len(tasks), tasks[0][:80],
                    _redact(f"{type(e).__name__}: {e}", *_secrets(dsn))[:300])
        return None
