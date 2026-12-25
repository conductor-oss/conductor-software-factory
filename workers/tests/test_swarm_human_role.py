"""Humans are passive in the swarm (AGENTS.md, Swarm Human-Role Policy): no swarm workflow waits on a person."""
import os


def test_swarm_workflows_never_wait_for_a_human():
    """No WAIT task and no humanAvailable input in any swarm workflow. A permission request waits for an
    approver inside its worker task (docs/PERMISSIONS.md), never in a WAIT task."""
    wf = os.path.join(os.path.dirname(__file__), "..", "workflows")
    # A QA run (docs/QA.md) is a swarm-shaped run: its charters go through swarm_item, and it waits for nobody.
    # A product run (docs/PRODUCT.md) decides everything itself and starts builds and QA runs: nobody is waited on.
    for name in ("swarm", "swarm_item", "qa", "product", "deploy"):
        text = open(os.path.join(wf, f"{name}.json"), encoding="utf-8").read()
        assert '"WAIT"' not in text and "humanAvailable" not in text, name
