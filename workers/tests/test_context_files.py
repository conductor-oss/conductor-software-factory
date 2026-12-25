"""Read-only context files appended to an agent's prompt."""

from __future__ import annotations

import pytest

from coding_agent.tasks import _append_context_files


def test_coding_context_is_read_only_bounded_and_ignores_empty(monkeypatch, tmp_path):
    root = tmp_path / "snapshots"
    root.mkdir()
    context = root / "context.md"
    context.write_text("authoritative spec")
    monkeypatch.setenv("OPENSPEC_SNAPSHOT_DIR", str(root))
    assert _append_context_files("prompt", [""]) == "prompt"
    assert "authoritative spec" in _append_context_files("prompt", [str(context)])
    outside = tmp_path / "outside.md"
    outside.write_text("no")
    with pytest.raises(ValueError, match="outside"):
        _append_context_files("prompt", [str(outside)])
