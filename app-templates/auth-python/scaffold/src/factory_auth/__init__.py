"""Server-side OIDC login and single-credential API keys. One store per relying party."""

import base64
import hashlib
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

import jwt
import httpx
from oauthlib.oauth2 import WebApplicationClient


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _https(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ValueError("expected an absolute HTTPS URL")
    return value


class Store:
    def __init__(self, filename):
        self.filename = filename
        Path(filename).touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(filename)) as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text())

    def _query(self, sql, *params):
        with closing(sqlite3.connect(self.filename)) as db, db:
            return db.execute(sql, params).fetchall()

    def issue(self, owner, scope, expires):
        if (
            not owner
            or not scope
            or not isinstance(expires, int)
            or expires <= time.time()
        ):
            raise ValueError("owner, scope and future expiry required")
        key = "ak_" + secrets.token_urlsafe(32)
        self._query(
            "INSERT INTO auth_keys VALUES (?,?,?,?)",
            _digest(key),
            owner,
            scope,
            expires,
        )
        return key

    def keys(self, owner):
        return self._query(
            "SELECT id, scope, expires FROM auth_keys WHERE owner=? ORDER BY id", owner
        )

    def revoke(self, owner, key_id):
        return bool(
            self._query(
                "DELETE FROM auth_keys WHERE owner=? AND id=? RETURNING id",
                owner,
                key_id,
            )
        )

    def authenticate(self, key, scope):
        if not isinstance(key, str) or len(key) != 46 or not key.startswith("ak_"):
            return None
        rows = self._query(
            "SELECT owner FROM auth_keys WHERE id=? AND scope=? AND expires>unixepoch()",
            _digest(key),
            scope,
        )
        return rows[0][0] if rows else None


class Login:
    def __init__(self, store, issuer, client_id, client_secret, redirect_uri, *, local_callback=False, profile=False):
        if (
            not client_id
            or not client_secret
            or urlsplit(issuer).query
            or urlsplit(redirect_uri).query
        ):
            raise ValueError(
                "expected a confidential client and fixed issuer and callback URLs without a query"
            )
        self.store, self.issuer, self.client_id, self.secret = (
            store,
            _https(issuer),
            client_id,
            client_secret,
        )
        self.profile = profile
        callback = urlsplit(redirect_uri)
        loopback = (local_callback and callback.scheme == "http" and callback.hostname in
                    ("localhost", "127.0.0.1", "::1") and not (callback.username or callback.password or callback.fragment))
        self.redirect_uri = redirect_uri if loopback else _https(redirect_uri)
        response = httpx.get(
            issuer.rstrip("/") + "/.well-known/openid-configuration",
            follow_redirects=False,
            timeout=None,
        )
        response.raise_for_status()
        metadata = response.json()
        if metadata["issuer"] != issuer:
            raise ValueError("issuer mismatch")
        self.authorize = _https(metadata["authorization_endpoint"])
        self.token = _https(metadata["token_endpoint"])
        self.jwks = jwt.PyJWKClient(_https(metadata["jwks_uri"]))

    def begin(self):
        state, binding, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        url = WebApplicationClient(self.client_id).prepare_request_uri(
            self.authorize,
            redirect_uri=self.redirect_uri,
            scope=["openid", "profile", "email"] if self.profile else ["openid"],
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
        self.store._query("DELETE FROM auth_attempts WHERE expires<=unixepoch()")
        self.store._query(
            "INSERT INTO auth_attempts VALUES (?,?,?,?,unixepoch()+600)",
            _digest(binding),
            state,
            nonce,
            verifier,
        )
        return url, binding

    def finish(self, binding, state, code):
        rows = self.store._query(
            "DELETE FROM auth_attempts WHERE binding=? AND state=? AND expires>unixepoch() RETURNING nonce,verifier",
            _digest(binding),
            state,
        )
        if not rows or not code:
            raise ValueError("invalid login attempt")
        nonce, verifier = rows[0]
        client = WebApplicationClient(self.client_id)
        response = httpx.post(
            self.token,
            content=client.prepare_request_body(
                code=code,
                code_verifier=verifier,
                redirect_uri=self.redirect_uri,
                include_client_id=False,
            ),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            auth=(quote_plus(self.client_id), quote_plus(self.secret)),
            follow_redirects=False,
            timeout=None,
        )
        response.raise_for_status()
        tokens = client.parse_request_body_response(response.text)
        identity = tokens["id_token"]
        key = self.jwks.get_signing_key_from_jwt(identity)
        claims = jwt.decode(
            identity,
            key.key,
            algorithms=["RS256"],
            audience=self.client_id,
            issuer=self.issuer,
            options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
        )
        if (
            not claims["sub"]
            or claims["nonce"] != nonce
            or claims.get("azp", self.client_id) != self.client_id
        ):
            raise ValueError("invalid identity")
        if (
            isinstance(claims["aud"], list)
            and len(claims["aud"]) > 1
            and "azp" not in claims
        ):
            raise ValueError("missing authorized party")
        user = {"issuer": self.issuer, "subject": claims["sub"]}
        if self.profile and isinstance(claims.get("name"), str):
            user["name"] = claims["name"].strip()[:120]
        if self.profile and claims.get("email_verified") is True and isinstance(claims.get("email"), str):
            user["email"] = claims["email"].strip()[:320]
        return user
