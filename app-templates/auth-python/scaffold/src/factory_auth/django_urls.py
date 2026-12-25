"""Optional Django reference routes. Mount at /auth/ with the standard database-backed sessions middleware."""

import json
import os
import time
from functools import lru_cache

from django.http import HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token, rotate_token
from django.urls import path
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from factory_auth import Login, Store


@lru_cache
def store():
    return Store(os.environ["AUTH_DB"])


@lru_cache
def provider():
    return Login(
        store(),
        *(
            os.environ[name]
            for name in (
                "OIDC_ISSUER",
                "OIDC_CLIENT_ID",
                "OIDC_CLIENT_SECRET",
                "OIDC_REDIRECT_URI",
            )
        ),
    )


def private(response):
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


def denied():
    return private(JsonResponse({"error": "authentication required"}, status=401))


@require_GET
def login(request):
    try:
        url, binding = provider().begin()
    except Exception:
        return private(JsonResponse({"error": "login is unavailable"}, status=503))
    response = private(HttpResponseRedirect(url))
    response.set_cookie(
        "__Host-oidc-flow",
        binding,
        max_age=600,
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )
    return response


@require_GET
def callback(request):
    try:
        if "error" in request.GET or any(
            len(request.GET.getlist(name)) != 1 for name in ("code", "state")
        ):
            raise ValueError("invalid response")
        if "iss" in request.GET and request.GET.getlist("iss") != [
            os.environ["OIDC_ISSUER"]
        ]:
            raise ValueError("issuer mismatch")
        user = provider().finish(
            request.COOKIES["__Host-oidc-flow"],
            request.GET["state"],
            request.GET["code"],
        )
    except Exception:
        response = denied()
    else:
        request.session.flush()
        request.session["factory_identity"] = user
        request.session.set_expiry(3600)
        rotate_token(request)
        response = private(HttpResponseRedirect("/auth/me"))
    response.delete_cookie("__Host-oidc-flow", path="/", samesite="Lax")
    return response


@require_GET
def me(request):
    user = request.session.get("factory_identity")
    return (
        private(JsonResponse({"identity": user, "csrf": get_token(request)}))
        if user
        else denied()
    )


@require_POST
@csrf_protect
def logout(request):
    request.session.flush()
    return private(JsonResponse({"logged_out": True}))


@require_http_methods(["GET", "POST"])
@csrf_protect
def keys(request):
    user = request.session.get("factory_identity")
    if not user:
        return denied()
    owner = json.dumps([user["issuer"], user["subject"]], separators=(",", ":"))
    if request.method == "GET":
        return private(
            JsonResponse(
                {
                    "keys": [
                        {"id": key, "scope": scope, "expires": expires}
                        for key, scope, expires in store().keys(owner)
                    ]
                }
            )
        )
    if request.POST.get("action") == "revoke":
        revoked = store().revoke(owner, request.POST.get("id", ""))
        return private(
            JsonResponse({"revoked": revoked}, status=200 if revoked else 404)
        )
    if request.POST.get("action") != "issue":
        return private(JsonResponse({"error": "unknown action"}, status=400))
    key = store().issue(owner, "profile:read", int(time.time()) + 86400)
    return private(JsonResponse({"key": key}, status=201))


@require_GET
def api_me(request):
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    owner = (
        store().authenticate(key, "profile:read")
        if scheme.lower() == "bearer"
        else None
    )
    if not owner:
        response = denied()
        response["WWW-Authenticate"] = "Bearer"
        return response
    return private(JsonResponse({"owner": owner}))


urlpatterns = [
    path("login", login),
    path("callback", callback),
    path("logout", logout),
    path("me", me),
    path("keys", keys),
    path("api/me", api_me),
]
