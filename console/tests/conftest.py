"""Test fixtures: keep chat-session writes out of the real home directory."""

from __future__ import annotations

import json

import pytest


@pytest.fixture(autouse=True)
def _isolate_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_STORAGE', 'files')
    monkeypatch.setenv('FACTORY_USAGE_DIR', str(tmp_path/'usage'))
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "harness-home"))



@pytest.fixture
def no_claude_credential(tmp_path, monkeypatch):
    """The console's host with the workers' Claude Code login and nothing the Anthropic SDK can use."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "no-sdk-config"))


@pytest.fixture(autouse=True)
def _test_actor_registry(tmp_path_factory, monkeypatch):
    """A known actor registry (closure plan WP7): ``human:ops@example.com``, bearer ``test-token``."""
    path = tmp_path_factory.mktemp("actors") / "actors.json"
    path.write_text(json.dumps({"tokens": {"test-token": {"name": "Ops", "email": "ops@example.com",
                                                          "authority": "human"}}}))
    monkeypatch.setenv("SWARM_ACTORS_FILE", str(path))


@pytest.fixture(autouse=True)
def _own_blackboard(tmp_path_factory, monkeypatch):
    """Every test writes to a board of its own. Starting a run records who started it on the run's board,
    so a launch test without this wrote a fact into the real ``workers/state/blackboard``."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path_factory.mktemp("board")))
    monkeypatch.delenv("SWARM_LEARNINGS_PG_DSN", raising=False)  # never the operator's learnings database
    monkeypatch.delenv("SWARM_BLACKBOARD_PG_DSN", raising=False)  # nor its run board
    monkeypatch.setenv("SWARM_TITLES", "off")  # no model call from a test: titles are made by console/titles.py
    # Shared mode unless a test turns worker domains on (its fake Conductor then answers which workers are online).
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    monkeypatch.delenv("WORKER_DRAIN_SHARED", raising=False)
    monkeypatch.setenv("WORKER_DOMAIN", "test-worker")
