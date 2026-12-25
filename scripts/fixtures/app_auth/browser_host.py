"""HTTPS test host for the shipped Django routes, using real database sessions and CSRF middleware."""

import os
import ssl
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler, make_server

from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.urls import include, path


class Quiet(WSGIRequestHandler):
    def log_message(self, *_):
        pass


if __name__ == "__main__":
    settings.configure(
        SECRET_KEY=os.urandom(32).hex(),
        DEBUG=False,
        ALLOWED_HOSTS=["127.0.0.1"],
        ROOT_URLCONF=__name__,
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.sessions"],
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": str(Path(os.environ["AUTH_DB"]).with_name("sessions.db")),
            }
        },
        MIDDLEWARE=[
            "django.contrib.sessions.middleware.SessionMiddleware",
            "django.middleware.csrf.CsrfViewMiddleware",
        ],
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
    )
    urlpatterns = [path("auth/", include("factory_auth.django_urls"))]
    app = get_wsgi_application()
    call_command("migrate", verbosity=0)
    with make_server("127.0.0.1", 0, app, handler_class=Quiet) as server:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(os.environ["SSL_CERT_FILE"], os.environ["PROOF_TLS_KEY"])
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.base_environ["HTTPS"] = "on"
        origin = f"https://127.0.0.1:{server.server_port}"
        os.environ["OIDC_REDIRECT_URI"] = origin + "/auth/callback"
        print(origin, flush=True)
        server.serve_forever()
