"""The evaluation gate: whether a model is registered. Pure, so the rule is tested without MLflow or a model.

A model is registered only when it meets every threshold and its primary metric beats the champion's by more than
``min_improvement``. With no champion yet, the thresholds alone decide.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

REGISTER, REJECT = "register", "reject"


@dataclass(frozen=True)
class Decision:
    outcome: str
    reasons: tuple[str, ...]

    @property
    def register(self) -> bool:
        return self.outcome == REGISTER


def decide(
    metrics: Mapping[str, float],
    thresholds: Mapping[str, float],
    primary: str,
    champion: Mapping[str, float] | None,
    min_improvement: float = 0.0,
) -> Decision:
    refused: list[str] = []
    for name, floor in sorted(thresholds.items()):
        value = metrics.get(name)
        if value is None:
            refused.append(f"{name} was not measured")
        elif value < floor:
            refused.append(f"{name} {value:.4f} is below the threshold {floor:.4f}")
    value = metrics.get(primary)
    if value is None:
        refused.append(f"the primary metric {primary} was not measured")
    elif champion is not None and primary in champion:
        if value <= champion[primary] + min_improvement:
            by = f" by more than {min_improvement:.4f}" if min_improvement else ""
            refused.append(f"{primary} {value:.4f} does not beat the champion's {champion[primary]:.4f}{by}")
    if refused:
        return Decision(REJECT, tuple(refused))
    passed = "meets every threshold" + (" and beats the champion" if champion is not None else " (no champion yet)")
    return Decision(REGISTER, (passed,))
