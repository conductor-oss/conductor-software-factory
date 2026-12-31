"""Compile reviewed Product charters into native sequences and fully joined parallel branches."""
from swarm.measure_graph import structured_tasks


def compile_charters(flows, inputs, shared, deps, rnd):
    steps, used = {}, set()
    for number, (key, flow) in enumerate(flows.items()):
        ref = flow["taskReferenceName"]
        if ref in used:
            ref = f"charter_{number}_{ref}"
        used.add(ref)
        params = {k: "${workflow.input." + ("ctx" if k in shared else f"e{number}") + "." + k + "}"
                  for k in inputs[key]}
        steps[key] = {**flow, "taskReferenceName": ref, "inputParameters": params, "optional": False}
    tasks = structured_tasks(steps, deps, fork_prefix="parallel_charters")
    return dict(name="product_round_graph", version=1, schemaVersion=2,
                description=f"Product round {rnd}. Each charter completes its work and review before handoff.",
                tasks=tasks or [dict(name="empty_round", taskReferenceName="empty_round", type="TERMINATE",
                                     inputParameters={"terminationStatus": "COMPLETED"})])
