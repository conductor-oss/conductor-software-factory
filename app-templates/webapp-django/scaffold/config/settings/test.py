"""pytest (pytest-django): SQLite by default, the PostgreSQL of scripts/with-postgres.sh when DATABASE_URL names it;
a fixed key, fast password hashing."""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-not-a-secret")

from config.settings.base import *  # noqa: E402, F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
