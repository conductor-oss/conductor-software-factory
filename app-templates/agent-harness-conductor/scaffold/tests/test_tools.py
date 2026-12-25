from harness import tools


def registry():
    return tools.with_mcp(tools.load_registry(), [{"name": "search_docs", "description": "Search the docs",
                                                    "inputSchema": {"type": "object"}}])


def test_the_model_is_offered_every_registry_and_mcp_tool():
    names = {s["name"] for s in tools.specs(registry())}
    assert {"get_time", "evaluate_rules", "wikipedia_summary", "search_docs"} <= names


def test_each_tool_call_runs_as_its_native_task_side_by_side():
    calls = [{"name": "get_time", "inputParameters": {"method": "get_time", "timezone": "UTC"}},
             {"name": "search_docs", "inputParameters": {"q": "x"}},
             {"name": "wikipedia_summary", "inputParameters": {"title": "Conductor"}},
             {"name": "nope", "inputParameters": {}}]
    fork = tools.dispatch(calls, registry(), "http://mcp/mcp", 1)
    types = [t["type"] for t in fork["dynamicTasks"]]
    assert types == ["SIMPLE", "CALL_MCP_TOOL", "HTTP", "NOOP"]
    assert all(t["optional"] for t in fork["dynamicTasks"])
    refs = [t["taskReferenceName"] for t in fork["dynamicTasks"]]
    assert len(set(refs)) == 4
    assert fork["dynamicTasksInput"][refs[1]] == {"mcpServer": "http://mcp/mcp", "method": "search_docs",
                                                   "arguments": {"q": "x"}}
    assert fork["dynamicTasksInput"][refs[2]]["http_request"]["uri"].endswith("/page/summary/Conductor")


def test_a_tool_result_is_found_under_its_loop_suffixed_reference():
    call = {"ref": "tool_1_0_get_time", "name": "get_time", "kind": "worker", "args": {}}
    assert "Monday" in tools.result_of(call, {"tool_1_0_get_time__2": {"weekday": "Monday"}})
    assert tools.result_of(call, {}) == "no result (the tool did not run)"


def test_conductors_method_key_is_not_passed_to_a_tool_and_a_failed_http_call_is_explained():
    fork = tools.dispatch([{"name": "get_time", "inputParameters": {"method": "get_time", "timezone": "UTC"}}],
                          registry(), "", 2)
    assert list(fork["dynamicTasksInput"].values()) == [{"timezone": "UTC"}]
    call = {"ref": "tool_2_0_wikipedia_summary", "name": "wikipedia_summary", "kind": "http", "args": {}}
    assert "403" in tools.result_of(call, {"tool_2_0_wikipedia_summary__2": {"response": "403 Forbidden"}})
