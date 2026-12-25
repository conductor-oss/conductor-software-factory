"""Actor identity for steering (roadmap H16, closure plan WP7, §7 open question #7).

"Human outranks" is only safe when the human is *identified*. The team trusts a configured registry of
actors — the security swarm's precedent of trusting only a configured identity — mapping a bearer token
to ``{name, email, authority}``. The console authenticates every steering write with it and stamps the
author as ``human:<email>``; workers derive a directive's authority from its author, so a directive that
merely *claims* ``authority: human`` without a registered human author ranks as an agent's.

Registry: ``$SWARM_ACTORS_FILE`` (default ``~/.conductor-code/actors.json``)::

    {"tokens": {"<secret token>": {"name": "Alex", "email": "operator@example.org", "authority": "human",
                                   "phones": ["+14155550100"]}}}

``phones`` is optional: the numbers a person texts the factory from (docs/WHATSAPP.md). A phone belongs
to one person; a message from it is authored as that person, exactly like a write made with their token.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from common import factory_db, factory_people

DEFAULT_PATH = os.path.join("~", ".conductor-code", "actors.json")
_ACTIVE_TOKENS = """FROM factory_actor_tokens t WHERE coalesce(t.actor->>'authority','human') <> 'human'
    OR EXISTS (SELECT 1 FROM factory_people p WHERE p.author='human:' || (t.actor->>'email') AND p.enabled=1)"""


def _path() -> str:
    return os.path.expanduser(os.environ.get("SWARM_ACTORS_FILE") or DEFAULT_PATH)


def load() -> dict:
    if factory_db.backend() != "files":
        return {'tokens': {digest: factory_people.actor_data(data) for digest, data in
                           factory_people.query('SELECT digest,actor ' + _ACTIVE_TOKENS)}}
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"tokens": {}}
    tokens = data.get("tokens") if isinstance(data, dict) else None
    return {"tokens": tokens if isinstance(tokens, dict) else {}}


def _write(data: dict) -> None:
    """Replace the registry in one step (a temporary file, then a rename), private to the user (0600): a
    token is a credential, and the console reads this file while the command line may be writing it."""
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def phone_key(number: str | None) -> str:
    """A phone number as its digits, so ``whatsapp:+1 (415) 555-0100`` and ``+14155550100`` are the same phone."""
    return "".join(ch for ch in str(number or "") if ch.isdigit())


def register(email: str, name: str = "", authority: str = "human", phone: str = "") -> str:
    """Add an actor to the registry and return its new bearer token. With ``phone`` for a person already
    registered, the phone is added to that person and no new token is made (returns ``""``). A phone held
    by someone else is refused: a message from it must have exactly one author."""
    import secrets
    email = str(email or "").strip()
    if "@" not in email:
        raise ValueError("an actor needs an email address")
    key = phone_key(phone)
    if phone and len(key) < 7:
        raise ValueError(f"{phone!r} is not a phone number; give it with its country code, like +14155550100")
    if factory_db.backend() != "files":
        with factory_people.token_writer() as (db, param, payload):
            rows = [(digest, factory_people.actor_data(data)) for digest, data in
                    db.execute('SELECT digest,actor FROM factory_actor_tokens')]
            if key and any(actor['email'] != email and key in map(phone_key, actor.get('phones', [])) for _,actor in rows):
                raise ValueError('that phone is already registered')
            mine = [(digest,actor) for digest,actor in rows if actor['email']==email]
            if key and mine:
                for digest,actor in mine:
                    actor['phones'] = sorted(set(actor.get('phones', [])) | {'+'+key})
                    db.execute(f'UPDATE factory_actor_tokens SET actor={payload} WHERE digest={param}',(json.dumps(actor),digest))
                return ''
            token = secrets.token_urlsafe(24)
            actor = {'name':name.strip() or email,'email':email,'authority':authority,'phones':['+'+key] if key else []}
            db.execute(f'INSERT INTO factory_actor_tokens VALUES({param},{payload})', (hashlib.sha256(token.encode()).hexdigest(),json.dumps(actor)))
            if authority=='human':
                db.execute(f'INSERT INTO factory_people(author,name,email) VALUES({param},{param},{param}) ON CONFLICT DO NOTHING', ('human:'+email,actor['name'],email.lower()))
            return token
    data = load()
    if key:
        for other in data["tokens"].values():
            if (isinstance(other, dict) and other.get("email") != email
                    and key in {phone_key(p) for p in other.get("phones") or []}):
                raise ValueError(f"that phone is already registered to {other.get('email')}")
    number = f"+{key}" if key else ""
    mine = [a for a in data["tokens"].values() if isinstance(a, dict) and a.get("email") == email]
    if number and mine:
        for a in mine:
            if number not in (a.get("phones") or []):
                a["phones"] = [*(a.get("phones") or []), number]
        _write(data)
        return ""
    token = secrets.token_urlsafe(24)
    data["tokens"][token] = {"name": name.strip() or email, "email": email, "authority": authority,
                             **({"phones": [number]} if number else {})}
    _write(data)
    return token


def _actor(actor: dict) -> dict:
    authority = str(actor.get("authority") or "human")
    name = str(actor.get("name") or actor["email"])
    # An agent holding a token (an approver agent deciding permission requests, docs/PERMISSIONS.md)
    # writes as itself, never as a person.
    author = f"human:{actor['email']}" if authority == "human" else f"agent:{name}"
    return {"name": name, "email": str(actor["email"]), "authority": authority, "author": author}


def resolve(token: str | None) -> dict | None:
    """The registered actor for a bearer token, or None."""
    if not token:
        return None
    if factory_db.backend() != "files":
        return resolve_digest(hashlib.sha256(str(token).strip().encode()).hexdigest())
    actor = load()["tokens"].get(str(token).strip())
    if not isinstance(actor, dict) or not actor.get("email"):
        return None
    return _actor(actor)


def resolve_digest(key):
    if factory_db.backend() != "files":
        rows = factory_people.query('SELECT actor FROM (SELECT digest,actor ' + _ACTIVE_TOKENS + ') active WHERE digest=%s', key)
        return _actor(factory_people.actor_data(rows[0][0])) if rows else None
    for token in load()['tokens']:
        if hashlib.sha256(token.encode()).hexdigest() == key:
            return resolve(token)
    return None


def _profiles_path():
    return Path(_path() + os.getenv("FACTORY_PROFILE_SUFFIX", ".people.db"))


def profile_actor(email: str, *, enroll=False, name="") -> dict | None:
    """Resolve a stable board author independently of their display name and contact address."""
    key = hashlib.sha256(email.encode()).hexdigest()
    if factory_db.backend() != "files":
        if enroll:
            factory_people.query('INSERT INTO factory_people(author,name) VALUES(%s,%s) ON CONFLICT(author) DO UPDATE SET name=coalesce(nullif(%s,\'\'),factory_people.name)', 'human:'+email, name or f'Factory user {key[:8]}', name or '')
        rows = factory_people.query('SELECT name FROM factory_people WHERE author=%s AND enabled=1', 'human:'+email)
        return _actor({'email':email,'name':rows[0][0]}) if rows else None
    path = _profiles_path()
    if enroll:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    elif not path.exists():
        return None
    with closing(sqlite3.connect(path)) as db, db:
        if enroll:
            db.execute("CREATE TABLE IF NOT EXISTS people(email TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1)")
            db.execute("INSERT INTO people(email,name) VALUES(?,?) ON CONFLICT(email) DO NOTHING",
                       (email, name or f"Factory user {key[:8]}"))
        row = db.execute("SELECT name FROM people WHERE email=? AND enabled=1", (email,)).fetchone()
    return _actor({"email": email, "name": row[0]}) if row else None


def _people() -> dict[str, str]:
    if factory_db.backend() != "files":
        return {author.removeprefix('human:'): name for author,name in factory_people.query('SELECT author,name FROM factory_people WHERE enabled=1')}
    path = _profiles_path()
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='people'").fetchone():
            return {}
        return dict(db.execute("SELECT email,name FROM people WHERE enabled=1"))


def by_phone(number: str | None) -> dict | None:
    """The registered person a phone belongs to (the shape ``resolve`` returns), or None. People only: an
    agent's token carries no phone."""
    key = phone_key(number)
    if not key:
        return None
    for actor in load()["tokens"].values():
        if (isinstance(actor, dict) and actor.get("email") and str(actor.get("authority") or "human") == "human"
                and key in {phone_key(p) for p in actor.get("phones") or []}):
            return _actor(actor)
    return None


def phones() -> dict[str, list[str]]:
    """Every registered person's phones, by email."""
    out: dict[str, list[str]] = {}
    for actor in load()["tokens"].values():
        if isinstance(actor, dict) and actor.get("email") and str(actor.get("authority") or "human") == "human":
            for p in actor.get("phones") or []:
                if p not in out.setdefault(str(actor["email"]), []):
                    out[str(actor["email"])].append(p)
    return {email: ps for email, ps in out.items() if ps}


def name_of(email: str) -> str:
    for actor in load()["tokens"].values():
        if isinstance(actor, dict) and actor.get("email") == email:
            return str(actor.get("name") or email)
    return _people().get(email, email)


def launch_record(run: str) -> dict:
    from common import blackboard as bb
    facts = bb.read_facts(run, kind="launched")
    return next((fact for fact in facts if fact.get('correlation_id', run) == run), {})


def _roles_db():
    path = Path(_path() + '.roles.db')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE IF NOT EXISTS admins(email TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS verified(author TEXT PRIMARY KEY,email TEXT NOT NULL)')
    return db


def local_operator():
    """Register the console's single operator so workers also recognize their steering authority."""
    email = "operator@localhost"
    actor = profile_actor(email, enroll=True, name="Local operator")
    if not actor:
        raise ValueError("The local operator account is disabled.")
    if factory_db.backend() != "files":
        factory_people.query("UPDATE factory_people SET email=%s, role_override='ADMIN' WHERE author=%s",
                             email, actor["author"])
    else:
        with closing(_roles_db()) as db, db:
            db.execute("INSERT OR IGNORE INTO admins VALUES(?)", (email,))
    return actor


def bootstrap_roles():
    if 'ADMIN_USERS' in os.environ:
        emails = set(os.environ['ADMIN_USERS'].lower().replace(',', ' ').split())
        if factory_db.backend() != "files":
            return factory_people.admins(emails)
        with closing(_roles_db()) as db, db:
            db.execute('DELETE FROM admins')
            db.executemany('INSERT INTO admins VALUES(?)', [(email,) for email in emails])


def verified_identity(author, email):
    if factory_db.backend() != "files":
        factory_people.query('UPDATE factory_people SET email=%s WHERE author=%s', str(email or '').strip().lower(), author)
        return
    with closing(_roles_db()) as db, db:
        db.execute('INSERT OR REPLACE INTO verified VALUES(?,?)', (author, str(email or '').strip().lower()))


def verified_email(author):
    if factory_db.backend() != "files":
        rows = factory_people.query('SELECT email FROM factory_people WHERE author=%s', author)
        return rows[0][0] if rows else ''
    with closing(_roles_db()) as db:
        row = db.execute('SELECT email FROM verified WHERE author=?', (author,)).fetchone()
        return row[0] if row else ''


def role(author):
    if factory_db.backend() != "files":
        if not author.startswith('human:'):
            return 'USER'
        rows = factory_people.query('SELECT role FROM factory_users WHERE author=%s AND enabled=1', author)
        return rows[0][0] if rows else 'USER'
    if not author.startswith('human:') or not Path(_path() + '.roles.db').is_file():
        return 'USER'
    email = author[6:].lower()
    with closing(_roles_db()) as db:
        if email.endswith('@factory.invalid'):
            match = db.execute('SELECT email FROM verified WHERE author=?', (author,)).fetchone()
            email = match[0] if match else ''
        return 'ADMIN' if db.execute('SELECT 1 FROM admins WHERE email=?', (email,)).fetchone() else 'USER'


def can_change(author, run):
    from common import blackboard as bb
    return role(author) == 'ADMIN' or bool(author and run and run not in ('.', '..') and bb._safe(run) == run
                                            and launch_record(run).get('author') == author)


def starter_display(run: str) -> dict:
    record = launch_record(run)
    saved = (record.get("data") or {}).get("starter")
    if isinstance(saved, dict) and not any(_profile_id(saved.get(k)) for k in ("name", "email")):
        return saved
    return display(record.get("author") or "")


def _profile_id(value) -> bool:
    value = str(value or "").removeprefix("human:")
    return value.endswith("@factory.invalid")


def display(author: str) -> dict:
    from common import blackboard as bb
    if not author.startswith("human:"):
        return {"name": author.removeprefix("agent:")} if author else {}
    email = author[6:]
    if _profile_id(author):
        if factory_db.backend() != "files":
            rows = factory_people.query('SELECT name,email FROM factory_users WHERE author=%s', author)
            name, address = rows[0] if rows else ("", "")
        else:
            raw = bb.backend_from_env().get(f"profiles/{hashlib.sha256(author.encode()).hexdigest()}")
            profile = json.loads(raw) if raw else {}
            name = profile.get("name") or name_of(email)
            address = verified_email(author) or profile.get("email")
        address = "" if _profile_id(address) else address or ""
        return {"name": (name if name and not _profile_id(name) else address or "Factory user"), "email": address}
    return {"name": name_of(email), "email": email}


def account_view(person: dict | None) -> dict | None:
    """The console account includes its stable author key and separate human-readable profile fields."""
    if person and _profile_id(person["author"]):
        return {**person, **display(person["author"])}
    return person


def sender_label(author: str) -> str:
    """The sender on a board note. Facts keep the stable actor ID for ownership and authority."""
    if _profile_id(author):
        person = display("human:" + author.removeprefix("human:"))
        return person.get("email") or person.get("name") or "Factory user"
    return author.removeprefix("human:")


def remember_display(author: str, identity: dict) -> None:
    from common import blackboard as bb
    profile = {"name": identity.get("name") or "Factory user", "email": identity.get("email") or ""}
    bb.backend_from_env().put(f"profiles/{hashlib.sha256(author.encode()).hexdigest()}", json.dumps(profile).encode())


def human_emails() -> set[str]:
    return set(_people()) | {str(a.get("email")) for a in load()["tokens"].values()
            if isinstance(a, dict) and a.get("email") and str(a.get("authority") or "human") == "human"}


def authority_of(author: str, *, humans: set[str] | None = None) -> str:
    """Derive authority from WHO wrote a directive, never from what it claims: a registered human
    (``human:<email>``) → ``human``; the monitor → ``monitor``; anyone else → ``agent``."""
    a = str(author or "")
    if a.startswith("human:"):
        return "human" if a.split(":", 1)[1] in (humans if humans is not None else human_emails()) else "agent"
    if a == "monitor":
        return "monitor"
    return "agent"
