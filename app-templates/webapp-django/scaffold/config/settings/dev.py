"""A laptop: DEBUG on, a fixed development key unless DJANGO_SECRET_KEY is set."""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "dev-only-not-a-secret")

from config.settings.base import *  # noqa: E402, F403

DEBUG = True
