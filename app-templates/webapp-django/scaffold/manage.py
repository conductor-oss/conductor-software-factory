#!/usr/bin/env python
"""Django's command line: runserver, migrate, makemigrations, createsuperuser, run_worker, register_workflows."""

import os
import sys


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
