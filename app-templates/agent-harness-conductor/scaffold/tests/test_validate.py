import json

from harness import validate


def test_the_harness_keeps_its_own_rules():
    assert validate.problems() == []


def test_an_http_call_to_a_model_provider_is_refused(tmp_path):
    (tmp_path / "workflows" / "tasks").mkdir(parents=True)
    (tmp_path / "harness").mkdir()
    (tmp_path / "workflows" / "bad.json").write_text(json.dumps({"version": 1, "tasks": [
        {"name": "x", "taskReferenceName": "x", "type": "HTTP",
         "inputParameters": {"http_request": {"uri": "https://api.openai.com/v1/chat/completions"}}},
        {"name": "w", "taskReferenceName": "w", "type": "SIMPLE"}]}))
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"tools": []}))
    found = "\n".join(validate.problems(tmp_path, tmp_path / "workflows", reg))
    assert "use LLM_CHAT_COMPLETE" in found and "has no worker" in found
