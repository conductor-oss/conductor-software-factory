"""The conversation: the first messages and each turn's tool results. LLM_CHAT_COMPLETE messages are {role, message}."""
from harness.paths import PROMPTS
from harness.tools import result_of


def first_messages(goal: str, system: str | None = None) -> list[dict]:
    if system is None:
        system = (PROMPTS / "system.md").read_text(encoding="utf-8").strip()
    return [{"role": "system", "message": system}, {"role": "user", "message": goal}]


def assistant_text(result, calls: list[dict]) -> str:
    said = result if isinstance(result, str) else ""
    asked = "; ".join(f"{c['name']}({c['args']})" for c in calls)
    return (said.strip() + "\n" if said.strip() else "") + (f"Calling: {asked}" if asked else "")


def observe(messages: list, assistant: str, calls: list, results: dict) -> list[dict]:
    """The conversation after a turn: the assistant's turn and every tool result, in the order the calls were made."""
    lines = [f"[{c['name']}] {result_of(c, results)}" for c in calls]
    return list(messages or []) + [{"role": "assistant", "message": assistant or "Calling tools."},
                                   {"role": "user", "message": "Tool results:\n" + "\n".join(lines)}]
