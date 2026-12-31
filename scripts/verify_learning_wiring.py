"""Read back the deployed v1 definitions and check the source of each learning handoff."""
import json
from pathlib import Path

from common import conductor_config


def handoffs(node):
    if isinstance(node, list):
        for item in node:
            yield from handoffs(item)
    if isinstance(node, dict):
        params = node.get("inputParameters", {})
        if "learningsGiven" in params:
            yield node["taskReferenceName"], params["learningsGiven"]
        for child in node.values():
            yield from handoffs(child)


def main():
    session = conductor_config.session()
    definitions = Path(__file__).resolve().parents[1] / "workers/workflows"
    stale = []
    for name in ("deploy", "product", "qa", "swarm_coder", "swarm", "swarm_item"):
        source = definitions / f"{name}.json"
        definition = json.loads(source.read_text())
        wanted = dict(handoffs(definition))
        if not wanted:
            raise SystemExit(f"No receipt bindings in {source}")
        deployed = conductor_config.api("GET", f"/metadata/workflow/{name}", session_=session)
        found = dict(handoffs(deployed))
        missing = [ref for ref, pointer in wanted.items() if found.get(ref) != pointer]
        print(f"{name}: {len(wanted) - len(missing)}/{len(wanted)} receipt inputs match", flush=True)
        stale.extend(f"{name}.{ref}" for ref in missing)
    if stale:
        raise SystemExit("Deployed learning handoffs differ: " + ", ".join(stale))


if __name__ == "__main__":
    main()
