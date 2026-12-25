"""scripts/cost_report.py: a run's transcripts priced by bucket, each model call counted once."""
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "cost_report.py"


def _load():
    spec = importlib.util.spec_from_file_location("cost_report", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_report_prices_each_call_once_by_bucket(tmp_path):
    session = tmp_path / "-x-cc-worktrees-swarm-abcd1234-run" / "s1.jsonl"
    session.parent.mkdir()
    first = {"input_tokens": 0, "cache_creation_input_tokens": 1_000_000, "cache_read_input_tokens": 0,
             "output_tokens": 0, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}}
    second = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 1_000_000,
              "output_tokens": 100_000}
    lines = [{"type": "assistant", "message": {"id": "m1", "model": "claude-opus-4-8", "usage": first}},
             {"type": "assistant", "message": {"id": "m1", "model": "claude-opus-4-8", "usage": first}},  # streamed twice
             {"type": "assistant", "message": {"id": "m2", "model": "claude-opus-4-8", "usage": second}}]
    session.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    out = _load().report(["abcd1234"], str(tmp_path))
    assert out["sessions"] == 1
    assert out["write"] == 10.0        # 1M 1-hour writes at 2x $5
    assert out["read"] == 0.5          # 1M reads at 0.1x $5
    assert out["output"] == 2.5        # 100k at $25
    assert out["usd"] == 13.0 and out["firstCallHitPct"] == 0
