"""The model card: what a registered model is, what it was trained on, and how it was judged."""

from __future__ import annotations

from collections.abc import Mapping

from mlpipeline.config import PipelineConfig
from mlpipeline.stages.features import feature_names


def render(
    cfg: PipelineConfig,
    version: str,
    run_id: str,
    metrics: Mapping[str, float],
    champion: Mapping[str, float] | None,
    data_sha256: str,
    reasons: list[str],
) -> str:
    name = cfg.registry.model_name
    lines = [
        f"# Model card: {name} v{version}",
        "",
        "## What it is",
        "",
        f"- Estimator: `{cfg.model.estimator}` with {dict(cfg.model.params)}",
        f"- Seed: {cfg.model.seed} (the estimator's random_state; the split hashes `{cfg.data.id_column}`)",
        f"- MLflow run: `{run_id}`; config hash: `{cfg.digest()}`",
        f"- Intended use: batch scoring of `{cfg.data.label}` for rows shaped like the training data. "
        "Not for decisions about a person without a human review.",
        "",
        "## Data",
        "",
        f"- Source: `{cfg.data.source}` (sha256 `{data_sha256}`)",
        f"- Held out: {cfg.data.test_pct}% of ids, never used in training",
        f"- Features: {', '.join(f'`{f}`' for f in feature_names(cfg.features))}",
        "",
        "## Evaluation (held-out set)",
        "",
        "| Metric | Value | Threshold | Champion before |",
        "|---|---|---|---|",
    ]
    for metric, value in sorted(metrics.items()):
        floor = cfg.gate.thresholds.get(metric)
        before = (champion or {}).get(metric)
        lines.append(
            f"| {metric} | {value:.4f} | {'' if floor is None else f'{floor:.4f}'} | "
            f"{'' if before is None else f'{before:.4f}'} |"
        )
    lines += ["", f"Gate: {'; '.join(reasons)}.", ""]
    return "\n".join(lines)
