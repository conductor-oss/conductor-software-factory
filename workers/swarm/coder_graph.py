"""Compile an architect's dependency graph into ordinary Conductor tasks.

Control nodes carry no work. The caller supplies a complete sequence of real tasks
for one pass through each workstream. Reject a graph if a join
would add dependencies the architect did not request.
"""
from graphlib import TopologicalSorter
from common.round_graph import CODING_LOOP
from swarm.measure_graph import structured_tasks


def compile_graph(streams, *, enclosing_depth=0):
    if not 0 <= enclosing_depth <= 3:
        raise ValueError("Invalid enclosing depth")
    if not streams:
        raise ValueError("The plan contains no workstreams")
    needs = {}
    bodies = {}
    for stream in streams:
        name = stream["id"]
        if name in needs or not stream["tasks"]:
            raise ValueError(f"Duplicate or empty workstream {name}")
        needs[name] = set(stream["dependsOn"])
        bodies[name] = stream["tasks"]
    unknown = set().union(*needs.values()) - needs.keys()
    if unknown:
        raise ValueError(f"Unknown prerequisites {sorted(unknown)}")
    ancestors = {}
    for name in TopologicalSorter(needs).static_order():
        parents = needs[name]
        ancestors[name] = parents.union(*(ancestors[p] for p in parents))

    leaves = {name: {"type": "stream", "taskReferenceName": name} for name in needs}
    skeleton = structured_tasks(leaves, needs)

    class CrossingDependencies(Exception):
        pass

    def expand(sequence, before):
        result = []
        for node in sequence:
            name = node["taskReferenceName"]
            if node["type"] == "stream":
                if before != ancestors[name]:
                    raise CrossingDependencies
                result.extend(bodies[name])
                before = before | {name}
            elif node["type"] == "FORK_JOIN":
                branches = [expand(branch, before) for branch in node["forkTasks"]]
                result.append({**node, "forkTasks": [b for b, _ in branches]})
                before = before.union(*(done for _, done in branches))
            elif node["type"] == "JOIN":
                targets = [branch[-1]["taskReferenceName"] for branch in result[-1]["forkTasks"]]
                result.append({**node, "joinOn": targets})
            else:
                raise ValueError(f"Unexpected graph node {node}")
        return result, before

    def dependency_branches():
        # A crossing partial order cannot be represented by nested fork/join alone.
        # Its branches read only their own prerequisite terminal task references.
        branches = []
        for n, (name, body) in enumerate(bodies.items()):
            predecessors = sorted(bodies[k][-1]["taskReferenceName"] for k in needs[name])
            gates = [dict(name="swarm_coder_checkpoint", type="SIMPLE", taskReferenceName=f"prerequisites_{n}",
                          inputParameters=dict(stage="dependencies", predecessors=predecessors))] if predecessors else []
            branches.append(gates + body)
        return [dict(type="FORK_JOIN", name="fork", taskReferenceName="workstreams", forkTasks=branches),
                dict(type="JOIN", name="join", taskReferenceName="workstreams_join",
                     joinOn=[b[-1]["taskReferenceName"] for b in branches])]

    try:
        graph, _ = expand(skeleton, set())
    except CrossingDependencies:
        graph = dependency_branches()
    refs = set()

    class DepthExceeded(ValueError):
        pass

    def verify(sequence, depth, inside_owner=False):
        for task in sequence:
            ref = task["taskReferenceName"]
            if ref in refs:
                raise ValueError(f"Duplicate task reference {ref}")
            refs.add(ref)
            kind = task["type"]
            if kind == "SUB_WORKFLOW" and not inside_owner and task["name"] == CODING_LOOP:
                child = task["subWorkflowParam"]["workflowDefinition"]
                if child["name"] != CODING_LOOP or task["subWorkflowParam"]["name"] != CODING_LOOP:
                    raise ValueError(f"Unexpected coding workflow for {ref}")
                verify(child["tasks"], depth, inside_owner=True)
                continue
            if kind == "DO_WHILE" and inside_owner and ref.endswith("_attempts"):
                # An item's build, test and review attempts (coder._coding_loop): one
                # bounded loop inside the owner's own workflow, counted as a level.
                if depth + 1 > 3:
                    raise DepthExceeded(f"{ref} would exceed three nesting levels")
                verify(task["loopOver"], depth + 1, inside_owner)
                continue
            if kind in {"DO_WHILE", "SUB_WORKFLOW", "START_WORKFLOW", "FORK_JOIN_DYNAMIC", "DYNAMIC"}:
                raise ValueError(f"{ref} has an unresolved execution depth")
            if kind in {"FORK_JOIN", "SWITCH"}:
                if depth + 1 > 3:
                    raise DepthExceeded(f"{ref} would exceed three nesting levels")
                for branch in [*task.get("forkTasks", []), task.get("loopOver", []),
                               *task.get("decisionCases", {}).values(), task.get("defaultCase", [])]:
                    verify(branch, depth + 1, inside_owner)
    try:
        verify(graph, enclosing_depth)
    except DepthExceeded:
        refs.clear()
        graph = dependency_branches()
        verify(graph, enclosing_depth)
    return graph
