"""Where the project's files are, wherever the workers run from."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "tools" / "registry.json"
RULES = ROOT / "rules"
PROMPTS = ROOT / "prompts"
WORKFLOWS = ROOT / "workflows"
