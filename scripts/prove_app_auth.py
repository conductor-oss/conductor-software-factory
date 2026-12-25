"""Generate and run all four auth libraries against a private HTTPS OIDC fixture. No tenant credentials."""

import argparse
import base64
import hashlib
import ipaddress
import json
import os
import secrets
import shutil
import ssl
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, unquote_plus, urlencode, urlsplit

import jwt
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))
from common import app_templates

FIXTURES = ROOT / "scripts/fixtures/app_auth"


def certificate(folder):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    ca, private = folder / "ca.pem", folder / "tls.pem"
    ca.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(ca, private)
    return ca, context


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        issuer = self.server.issuer
        target = urlsplit(self.path)
        if target.path.endswith("/.well-known/openid-configuration"):
            return self.json(
                dict(
                    issuer=issuer,
                    authorization_endpoint=issuer.rstrip("/") + "/authorize",
                    token_endpoint=issuer.rstrip("/") + "/token",
                    jwks_uri=issuer.rstrip("/") + "/keys",
                    response_types_supported=["code"],
                    subject_types_supported=["public"],
                    id_token_signing_alg_values_supported=["RS256"],
                    scopes_supported=["openid", "profile", "email"],
                    token_endpoint_auth_methods_supported=["client_secret_basic"],
                    code_challenge_methods_supported=["S256"],
                )
            )
        if target.path == "/tenant/keys":
            jwk = json.loads(
                jwt.algorithms.RSAAlgorithm.to_jwk(self.server.signer.public_key())
            )
            return self.json({"keys": [dict(jwk, kid="test", alg="RS256", use="sig")]})
        if target.path == "/tenant/authorize":
            query = {key: values[0] for key, values in parse_qs(target.query).items()}
            client = query.get("client_id")
            registration = self.server.clients.get(client)
            if not registration:
                return self.json({"error": "unknown_client"}, 400)
            expected = dict(
                redirect_uri=registration[0],
                scope=getattr(self.server, "scope", "openid"),
                response_type="code",
                code_challenge_method="S256",
            )
            if any(
                query.get(key) != value for key, value in expected.items()
            ) or not all(
                query.get(key) for key in ("nonce", "state", "code_challenge")
            ):
                return self.json({"error": "invalid_request"}, 400)
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            if self.server.require_login and (
                query.get("prompt") == "login" or not cookies.get("__Host-idp")
                or cookies["__Host-idp"].value != self.server.session_cookie
            ):
                ticket = secrets.token_urlsafe(32)
                self.server.prompts[ticket] = target.path + "?" + urlencode({key: value for key, value in query.items() if key != "prompt"})
                return self.json({"signin_ticket": ticket}, 401)
            code = secrets.token_urlsafe(24)
            self.server.codes[code] = query
            self.send_response(302)
            self.send_header(
                "Location",
                registration[0]
                + "?"
                + urlencode({"state": query["state"], "code": code}),
            )
            self.end_headers()
            return
        self.send_error(404)

    def do_POST(self):
        if self.path == "/tenant/signin":
            form = parse_qs(
                self.rfile.read(int(self.headers["Content-Length"])).decode()
            )
            location = self.server.prompts.pop(form.get("ticket", [""])[0], None)
            if not location or form.get("password") != [self.server.password]:
                return self.json({"error": "denied"}, 403)
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header(
                "Set-Cookie",
                f"__Host-idp={self.server.session_cookie}; Path=/; Secure; HttpOnly; SameSite=Lax",
            )
            self.end_headers()
            return
        if self.path != "/tenant/token":
            return self.send_error(404)
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        query = self.server.codes.pop(form.get("code", [""])[0], None)
        scheme, _, credential = self.headers.get("Authorization", "").partition(" ")
        credentials = (
            [
                unquote_plus(part)
                for part in base64.b64decode(credential).decode().split(":", 1)
            ]
            if scheme == "Basic"
            else []
        )
        verifier = form.get("code_verifier", [""])[0]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        if (
            not query
            or credentials
            != [query["client_id"], self.server.clients[query["client_id"]][1]]
            or challenge != query["code_challenge"]
            or form.get("grant_type") != ["authorization_code"]
            or form.get("redirect_uri") != [query["redirect_uri"]]
        ):
            return self.json({"error": "invalid_grant"}, 400)
        now = int(time.time())
        claims = dict(
            iss=self.server.issuer,
            aud=query["client_id"],
            sub=getattr(self.server, 'subject', 'local-user'),
            iat=now,
            exp=now + 300,
            nonce=query["nonce"],
        )
        if "profile" in query["scope"].split():
            claims["name"] = "Test operator"
        if "email" in query["scope"].split():
            claims.update(email=getattr(self.server, 'email', 'operator@example.test'),
                          email_verified=getattr(self.server, 'email_verified', True))
        claims.update(
            {
                "nonce": {"nonce": "other"},
                "audience": {"aud": "different-app"},
                "issuer": {"iss": "https://other.invalid/"},
                "expired": {"exp": now - 600},
                "future": {"iat": now + 600},
                "party": {"azp": "other-client"},
                "multiple-audiences": {"aud": [query["client_id"], "other-client"]},
            }.get(self.server.mode, {})
        )
        key = (
            self.server.wrong_signer
            if self.server.mode == "signature"
            else self.server.signer
        )
        token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})
        self.json(
            dict(
                access_token=secrets.token_urlsafe(32),
                token_type="Bearer",
                expires_in=300,
                id_token=token,
            )
        )


def prepare(language, project, env):
    project.mkdir()
    template = app_templates.catalog()["auth-" + language]
    app_templates.apply(str(project), template, scaffold=True)
    if language == "go":
        folder = project / "cmd/proof"
        folder.mkdir(parents=True)
        shutil.copy(FIXTURES / "driver.go", folder / "main.go")
    app_templates.name_project(str(project), "Proof " + language)
    assert app_templates.check(str(project))["ok"]
    subprocess.run(["sh", "scripts/check.sh"], cwd=project, env=env, check=True)
    if language == "go":
        subprocess.run(
            ["go", "build", "-o", "proof", "./cmd/proof"], cwd=project, check=True
        )
        return ["./proof"]
    if language == "java":
        cp = (
            "target/classes"
            + os.pathsep
            + (project / "target/test-classpath").read_text().strip()
        )
        shutil.copy(FIXTURES / "Driver.java", project)
        subprocess.run(["javac", "-cp", cp, "Driver.java"], cwd=project, check=True)
        return ["java", "-cp", "." + os.pathsep + cp, "Driver"]
    if language == "python":
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                ".venv/bin/python",
                "Django>=5.2,<6.1",
            ],
            cwd=project,
            env=env,
            check=True,
        )
        return [str(project / ".venv/bin/python"), str(FIXTURES / "driver.py")]
    shutil.copy(FIXTURES / "driver.mjs", project)
    return ["node", "driver.mjs"]


def exercise(project, command, server, env):
    def run(action, *args, accepted=True):
        proc = subprocess.run(
            [*command, action],
            cwd=project,
            env=env,
            input="\n".join(args) + "\n",
            text=True,
            capture_output=True,
        )
        if (proc.returncode == 0) != accepted:
            # Do not dump a command's stdout, which can contain the browser binding, or token response bodies.
            raise RuntimeError(
                f"{project.name}: {action}, mode={server.mode}, expected success={accepted}, exit={proc.returncode}"
            )
        return proc.stdout.splitlines()

    for mode in (
        "valid",
        "nonce",
        "audience",
        "issuer",
        "expired",
        "signature",
        "future",
        "party",
        "multiple-audiences",
    ):
        server.mode = mode
        url, binding = run("begin")
        response = requests.get(url, verify=env["SSL_CERT_FILE"], allow_redirects=False)
        assert response.status_code == 302
        query = parse_qs(urlsplit(response.headers["Location"]).query)
        code, state = query["code"][0], query["state"][0]
        if mode == "valid":
            run("finish", "wrong-binding", state, code, accepted=False)
            run("finish", binding, "wrong-state", code, accepted=False)
            assert run("finish", binding, state, code) == [server.issuer, "local-user"]
            run("finish", binding, state, code, accepted=False)
        else:
            run("finish", binding, state, code, accepted=False)
    print(
        f"{project.name}: verified HTTPS discovery, browser binding, PKCE exchange, identity, replay and eight invalid-token cases",
        flush=True,
    )


def browser_routes(project, server, env, root):
    server.mode = "valid"
    with subprocess.Popen(
        [str(project / ".venv/bin/python"), str(FIXTURES / "browser_host.py")],
        cwd=project,
        env=dict(env, PROOF_TLS_KEY=str(root / "tls.pem")),
        stdout=subprocess.PIPE,
        text=True,
    ) as host:
        try:
            origin = host.stdout.readline().strip()
            assert origin.startswith("https://127.0.0.1:"), (
                "reference host failed to start"
            )
            previous = server.clients["test-app"]
            server.clients["test-app"] = (origin + "/auth/callback", previous[1])
            server.require_login = True
            with requests.Session() as browser:
                browser.verify = env["SSL_CERT_FILE"]
                browser.headers["Origin"] = origin
                assert browser.get(origin + "/auth/me").status_code == 401
                prompt = browser.get(origin + "/auth/login")
                assert prompt.status_code == 401 and prompt.url.startswith(
                    server.issuer.rstrip("/") + "/authorize?"
                )
                me = browser.post(
                    server.issuer.rstrip("/") + "/signin",
                    data={
                        "ticket": prompt.json()["signin_ticket"],
                        "password": server.password,
                    },
                )
                assert me.status_code == 200 and me.json()["identity"] == {
                    "issuer": server.issuer,
                    "subject": "local-user",
                }
                assert not browser.cookies.get(
                    "__Host-oidc-flow"
                ) and browser.cookies.get("sessionid")
                assert (
                    browser.post(
                        origin + "/auth/keys", data={"action": "issue"}
                    ).status_code
                    == 403
                )
                headers = {"X-CSRFToken": me.json()["csrf"]}
                issued = browser.post(
                    origin + "/auth/keys", data={"action": "issue"}, headers=headers
                )
                assert (
                    issued.status_code == 201
                    and issued.headers["Cache-Control"] == "no-store"
                )
                key = issued.json()["key"]
                listing = browser.get(origin + "/auth/keys")
                assert key not in listing.text
                key_id = listing.json()["keys"][0]["id"]
                authorization = {"Authorization": "Bearer " + key}
                assert (
                    requests.get(
                        origin + "/auth/api/me",
                        headers=authorization,
                        verify=browser.verify,
                    ).status_code
                    == 200
                )
                assert browser.post(
                    origin + "/auth/keys",
                    data={"action": "revoke", "id": key_id},
                    headers=headers,
                ).json()["revoked"]
                assert (
                    requests.get(
                        origin + "/auth/api/me",
                        headers=authorization,
                        verify=browser.verify,
                    ).status_code
                    == 401
                )
                expiring = browser.post(
                    origin + "/auth/keys", data={"action": "issue"}, headers=headers
                ).json()["key"]
                with sqlite3.connect(env["AUTH_DB"]) as db:
                    db.execute(
                        "UPDATE auth_keys SET expires=unixepoch()-1 WHERE id=?",
                        (hashlib.sha256(expiring.encode()).hexdigest(),),
                    )
                assert (
                    requests.get(
                        origin + "/auth/api/me",
                        headers={"Authorization": "Bearer " + expiring},
                        verify=browser.verify,
                    ).status_code
                    == 401
                )
                assert (
                    browser.post(origin + "/auth/logout", headers=headers).status_code
                    == 200
                )
                assert browser.get(origin + "/auth/me").status_code == 401
                callback = "https://second.invalid/auth/callback"
                secret = secrets.token_urlsafe(32)
                server.clients["second-app"] = (callback, secret)
                other_env = dict(
                    env,
                    OIDC_CLIENT_ID="second-app",
                    OIDC_CLIENT_SECRET=secret,
                    OIDC_REDIRECT_URI=callback,
                    AUTH_DB=str(root / "second.db"),
                )
                driver = [
                    str(project / ".venv/bin/python"),
                    str(FIXTURES / "driver.py"),
                ]
                url, binding = subprocess.check_output(
                    [*driver, "begin"], env=other_env, text=True
                ).splitlines()
                assert (
                    requests.get(
                        url, verify=browser.verify, allow_redirects=False
                    ).status_code
                    == 401
                )
                silent = browser.get(url, allow_redirects=False)
                assert silent.status_code == 302 and silent.headers[
                    "Location"
                ].startswith(callback + "?")
                query = parse_qs(urlsplit(silent.headers["Location"]).query)
                identity = subprocess.run(
                    [*driver, "finish"],
                    env=other_env,
                    input="\n".join([binding, query["state"][0], query["code"][0]]),
                    text=True,
                    capture_output=True,
                    check=True,
                )
                assert identity.stdout.splitlines() == [server.issuer, "local-user"]
            server.clients["test-app"] = previous
            server.require_login = False
            print(
                "Django HTTPS app: session, CSRF, key issue/use/list/revoke/expiry and logout; a second client signs in via the same provider session without another prompt",
                flush=True,
            )
        finally:
            host.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--language", choices=("go", "python", "java", "typescript"), action="append"
    )
    languages = parser.parse_args().language or ("go", "python", "java", "typescript")
    with tempfile.TemporaryDirectory(prefix="factory-auth-") as directory:
        root = Path(directory)
        ca, context = certificate(root)
        trust = root / "trust.p12"
        subprocess.run(
            [
                "keytool",
                "-importcert",
                "-noprompt",
                "-alias",
                "test",
                "-file",
                str(ca),
                "-keystore",
                str(trust),
                "-storepass",
                "changeit",
            ],
            check=True,
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.issuer = f"https://localhost:{server.server_port}/tenant/"
        server.redirect = "https://client.invalid/auth/callback"
        server.secret = secrets.token_urlsafe(32)
        server.codes = {}
        server.clients = {"test-app": (server.redirect, server.secret)}
        server.require_login = False
        server.prompts = {}
        server.password = secrets.token_urlsafe(32)
        server.session_cookie = secrets.token_urlsafe(32)
        server.signer, server.wrong_signer = (
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            for _ in range(2)
        )
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for language in languages:
                project = root / language
                env = dict(
                    os.environ,
                    OIDC_ISSUER=server.issuer,
                    OIDC_CLIENT_ID="test-app",
                    OIDC_CLIENT_SECRET=server.secret,
                    OIDC_REDIRECT_URI=server.redirect,
                    AUTH_DB=str(project / "auth.db"),
                )
                command = prepare(language, project, env)
                env.update(
                    SSL_CERT_FILE=str(ca),
                    REQUESTS_CA_BUNDLE=str(ca),
                    NODE_EXTRA_CA_CERTS=str(ca),
                    JAVA_TOOL_OPTIONS=f"-Djavax.net.ssl.trustStore={trust} -Djavax.net.ssl.trustStorePassword=changeit",
                )
                exercise(project, command, server, env)
                if language == "python":
                    browser_routes(project, server, env, root)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    main()
