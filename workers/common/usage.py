"""One durable row per metered invocation and model; calendar days are UTC."""
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from common import actors, blackboard, factory_db

SCHEMA = """CREATE TABLE IF NOT EXISTS factory_model_usage (
    invocation TEXT NOT NULL, model TEXT NOT NULL, provider TEXT NOT NULL, day TEXT NOT NULL,
    run_id TEXT NOT NULL, actor TEXT NOT NULL, tokens BIGINT NOT NULL, micro_usd BIGINT NOT NULL,
    basis TEXT NOT NULL, PRIMARY KEY(invocation, model))"""


# Keep older workers and historical total-only rows readable during rolling reloads.
DETAIL_SCHEMA = """CREATE TABLE IF NOT EXISTS factory_model_usage_tokens (
    invocation TEXT NOT NULL, model TEXT NOT NULL, input_tokens BIGINT NOT NULL,
    output_tokens BIGINT NOT NULL, cache_read_tokens BIGINT NOT NULL, cache_write_tokens BIGINT NOT NULL,
    PRIMARY KEY(invocation,model), FOREIGN KEY(invocation,model) REFERENCES factory_model_usage(invocation,model))"""

TOKEN_FIELDS = ('inputTokens', 'outputTokens', 'cacheReadInputTokens', 'cacheCreationInputTokens')


def token_parts(counts):
    return dict(zip(TOKEN_FIELDS, (int(counts.get(key) or 0) for key in
                    ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))))


@contextmanager
def database():
    store = blackboard.backend_from_env()
    if factory_db.backend() == "sqlite":
        with factory_db.sqlite_db() as db:
            db.execute(SCHEMA)
            db.execute(DETAIL_SCHEMA)
            yield db, "?"
    elif getattr(store, 'dsn', None):
        import psycopg
        with psycopg.connect(store.dsn) as db:
            if not db.execute("SELECT to_regclass('factory_model_usage_tokens')").fetchone()[0]:
                db.execute("SELECT pg_advisory_xact_lock(hashtext('factory_model_usage'))")
                db.execute(SCHEMA)
                db.execute(DETAIL_SCHEMA)
            yield db, '%s'
    else:
        folder = Path(os.environ.get('FACTORY_USAGE_DIR') or getattr(store, 'root', '') or blackboard._default_dir())
        folder.mkdir(exist_ok=True, parents=True)
        db = sqlite3.connect(folder / 'usage.sqlite3')
        try:
            with db:
                db.execute(SCHEMA)
                db.execute(DETAIL_SCHEMA)
                yield db, '?'
        finally:
            db.close()


def record(invocation, run, backend, model, result, *, at=None, author=None):
    breakdown = result.get('model_usage') or {}
    if not breakdown and not (result.get('tokens') or result.get('cost_usd')):
        return
    # A model served at the local model server (common/local_model.py) is nobody's bill, whichever agent ran it.
    provider = 'Local' if result.get('endpoint') == 'local' else {
        'claude': 'Anthropic', 'codex': 'OpenAI', 'antigravity': 'Google'}.get(backend, backend or 'Unknown')
    entries = [(name, sum(int(data.get(key) or 0) for key in TOKEN_FIELDS),
        data.get('costUSD', 0), data.get('basis', 'reported')) for name, data in breakdown.items()]
    if not entries:
        entries = [(result.get('model') or model or 'Unknown', result.get('tokens', 0), result.get('cost_usd', 0),
                    'reported' if backend == 'claude' and result.get('reported_cost') else 'estimated')]
    if not breakdown and result.get('subagents'):
        name, tokens, usd, basis = entries.pop()
        totals = {}
        children = result['subagents']
        for child in children:
            values = totals.setdefault(child.get('model') or 'Unknown', [0, 0.0])
            values[0] += child['tokens']
            values[1] += child['costUsd']
        parent = totals.setdefault(name, [0, 0.0])
        parent[0] += tokens - sum(child['tokens'] for child in children)
        parent[1] += usd - sum(child['costUsd'] for child in children)
        entries = [(key, *values, basis) for key, values in totals.items()]
    author = author or (actors.launch_record(run).get('author') if run else None) or 'Unattributed'
    day = (at or datetime.now(timezone.utc)).astimezone(timezone.utc).date().isoformat()
    with database() as (db, param):
        for name, tokens, usd, basis in entries:
            inserted = db.execute('INSERT INTO factory_model_usage VALUES (' + ','.join([param]*9) +
                       ') ON CONFLICT(invocation,model) DO NOTHING', (invocation, name, provider, day, run,
                       author, int(tokens or 0), round(float(usd or 0)*1_000_000), basis)).rowcount
            counts = breakdown.get(name) or result.get('token_parts') or {}
            if inserted and counts and any(key in counts for key in TOKEN_FIELDS) and not (
                    result.get('subagents') and not breakdown):
                fresh, output, cached, written = (int(counts.get(k) or 0) for k in TOKEN_FIELDS)
                if fresh + cached + written + output == tokens:
                    db.execute('INSERT INTO factory_model_usage_tokens VALUES (' + ','.join([param]*6) + ')',
                               (invocation, name, fresh + cached + written, output, cached, written))


def anthropic_response(response, model, run='', author=None):
    from common.cost import price_usage, usage_tokens
    counts = getattr(response, 'usage', None)
    if counts is not None:
        model = getattr(response, 'model', None) or model
        counts = counts.model_dump() if hasattr(counts, 'model_dump') else vars(counts) if not isinstance(counts, dict) else counts
        record(getattr(response, 'id', None) or uuid.uuid4().hex, run, 'claude', model,
               {'tokens': usage_tokens(counts), 'cost_usd': price_usage(counts, model), 'token_parts': token_parts(counts)}, author=author)


def costs_by_run(runs):
    """Metered dollars per execution. Missing rows distinguish legacy runs from measured zero cost."""
    ids = sorted(set(runs))
    totals = {}
    with database() as (db, param):
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            placeholders = ','.join([param] * len(batch))
            rows = db.execute('SELECT run_id,SUM(micro_usd) FROM factory_model_usage '
                              f'WHERE run_id IN ({placeholders}) GROUP BY run_id', batch)
            totals.update((run, int(micro) / 1_000_000) for run, micro in rows)
    return totals


def daily(start=None, end=None):
    bounded = start is not None or end is not None
    if bounded:
        try:
            valid = (date.fromisoformat(start).isoformat() == start and
                     date.fromisoformat(end).isoformat() == end and start <= end)
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError('Choose a start and end date in YYYY-MM-DD order, with the start no later than the end.')
    with database() as (db, param):
        where = f'WHERE day BETWEEN {param} AND {param} ' if bounded else ''
        rows = db.execute('SELECT day,actor,provider,model,basis,SUM(tokens),SUM(micro_usd) FROM factory_model_usage '
                          + where + 'GROUP BY day,actor,provider,model,basis ORDER BY day DESC,actor,provider,model,basis',
                          (start, end) if bounded else ()).fetchall()
    names = {actor: actors.display(actor) for actor in {row[1] for row in rows}}
    return [dict(day=day, user=names[actor].get('email') or names[actor].get('name') or actor, actor=actor,
                 provider=provider, model=model, basis=basis, tokens=int(tokens), usd=int(cost)/1_000_000)
            for day, actor, provider, model, basis, tokens, cost in rows]
