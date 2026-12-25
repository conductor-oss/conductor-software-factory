import pytest

from harness import history, integrations, rules


def test_the_first_matching_rule_decides():
    table = rules.load("discounts")
    assert rules.evaluate(table, {"amount": 1500, "tier": "gold"}) == {"discount": 0.15}
    assert rules.evaluate(table, {"amount": 1500, "tier": "silver"}) == {"discount": 0.1}
    assert rules.evaluate(table, {"amount": 10, "tier": "silver"}) == {"discount": 0}


def test_a_table_outside_rules_is_refused():
    with pytest.raises(ValueError):
        rules.load("../secrets")


def test_a_turn_adds_the_assistant_and_every_tool_result():
    calls = [{"ref": "tool_0_0_get_time", "name": "get_time", "kind": "worker", "args": {}}]
    out = history.observe([{"role": "user", "message": "hi"}], "Calling: get_time", calls,
                          {"tool_0_0_get_time": {"iso": "x"}})
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert "[get_time]" in out[-1]["message"]


def test_the_time_tool_names_the_zone_and_refuses_an_unknown_one():
    assert integrations.current_time("UTC")["timezone"] == "UTC"
    with pytest.raises(ValueError):
        integrations.current_time("Mars/Olympus")
