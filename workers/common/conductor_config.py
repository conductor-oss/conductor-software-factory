"""Build Conductor Python SDK configuration from worker environment.

The upstream SDK currently discovers these variables itself. Keeping the wiring
explicit here prevents a future SDK default change and, importantly, rejects a
partial key/secret pair instead of silently polling without authentication.
"""

from __future__ import annotations

import json
import os
import urllib.request

from conductor.client.configuration.configuration import Configuration
from conductor.client.configuration.settings.authentication_settings import AuthenticationSettings


def configuration_from_env() -> Configuration:
    key = os.environ.get("CONDUCTOR_AUTH_KEY", "")
    secret = os.environ.get("CONDUCTOR_AUTH_SECRET", "")
    if bool(key) != bool(secret):
        missing = "CONDUCTOR_AUTH_SECRET" if key else "CONDUCTOR_AUTH_KEY"
        raise RuntimeError(f"{missing} must be set when using Conductor key/secret authentication")
    if key and secret:
        return Configuration(authentication_settings=AuthenticationSettings(
            key_id=key,
            key_secret=secret,
        ))
    return Configuration()


def session() -> tuple[str, dict]:
    """The server and the authentication headers for direct REST calls (resolve once per batch of calls)."""
    from conductor.client.http.api_client import ApiClient
    config = configuration_from_env()
    auth = ApiClient(configuration=config).get_authentication_headers() or {}
    return config.host, {"Content-Type": "application/json", **(auth.get("header") or {})}


def api(method: str, path: str, body: dict | None = None, *, session_: tuple[str, dict] | None = None):
    """One authenticated call to the configured Conductor server: the parsed JSON answer, or its text."""
    host, headers = session_ or session()
    request = urllib.request.Request(
        f"{host}{path}", method=method, data=json.dumps(body).encode() if body is not None else None,
        headers=headers)
    with urllib.request.urlopen(request) as response:  # noqa: S310 - the configured Conductor server
        text = response.read().decode("utf-8")
    try:
        # Agent output stored in a workflow can carry raw control characters.
        return json.loads(text, strict=False)
    except ValueError:
        return text
