"""Factory-owned paths. Importing this module never reads credentials or migrates state."""
import os
from pathlib import Path


def home():
    configured = os.getenv("CSF_HOME") or os.getenv("CONDUCTOR_HARNESS_HOME")
    path = Path(configured or "~/.csf").expanduser()
    if not path.is_absolute():
        raise ValueError("CSF_HOME must be absolute so workers and console share storage")
    return path


def state():
    return Path(os.environ.get("STATE_DIR") or home() / "state").expanduser()


def cache(name):
    return str(home() / "cache" / name)
