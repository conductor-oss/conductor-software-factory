"""The steps: each stage over files and MLflow, as the workflow runs them and the local runner chains them.

A step reads its input (a Parquet file, an MLflow model URI), runs its stage and returns a small summary, which is
what a Conductor task returns: data travels as files and models as MLflow URIs, never in a workflow payload.
``run_all`` is the workflow's order, gate included, for a run without a server.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import polars as pl

from mlpipeline import model_card, registry, storage
from mlpipeline.config import PipelineConfig, Settings, load_config
from mlpipeline.stages.evaluate import evaluate
from mlpipeline.stages.features import build_features, feature_names, matrix
from mlpipeline.stages.gate import decide
from mlpipeline.stages.predict import predict
from mlpipeline.stages.prepare import prepare, read_csv
from mlpipeline.stages.train import train

log = logging.getLogger(__name__)


def config(settings: Settings, path: str = "") -> PipelineConfig:
    return load_config(Path(path) if path else settings.ml_config)


def prepare_step(settings: Settings, cfg: PipelineConfig, run_id: str) -> dict[str, Any]:
    data = cfg.data.source.read_bytes()
    rows = prepare(read_csv(data), cfg)
    out = storage.write_parquet(rows, storage.work_file(settings.data_dir, run_id, "prepare"))
    test_rows = rows.filter(pl.col("split") == "test").height
    log.info("prepare run=%s rows=%d test=%d source=%s", run_id, rows.height, test_rows, cfg.data.source)
    return {
        "path": str(out),
        "rows": rows.height,
        "trainRows": rows.height - test_rows,
        "testRows": test_rows,
        "dataSha256": storage.sha256_bytes(data),
    }


def features_step(settings: Settings, cfg: PipelineConfig, run_id: str, path: str) -> dict[str, Any]:
    features = build_features(storage.read_parquet(Path(path)), cfg)
    out = storage.write_parquet(features, storage.work_file(settings.data_dir, run_id, "features"))
    return {"path": str(out), "features": feature_names(cfg.features)}


def train_step(settings: Settings, cfg: PipelineConfig, run_id: str, path: str, data_sha256: str) -> dict[str, Any]:
    features = storage.read_parquet(Path(path))
    model = train(features, cfg)
    params: dict[str, Any] = {
        "estimator": cfg.model.estimator,
        "seed": cfg.model.seed,
        "test_pct": cfg.data.test_pct,
        "config_digest": cfg.digest(),
        "data_sha256": data_sha256,
        **{f"param.{k}": v for k, v in cfg.model.params.items()},
    }
    sample = matrix(features.filter(pl.col("split") == "train").head(5), cfg.features)
    mlflow_run_id, model_uri = registry.log_training(settings, model, sample, params, {"pipeline_run_id": run_id})
    log.info("train run=%s mlflow_run=%s model=%s seed=%d", run_id, mlflow_run_id, model_uri, cfg.model.seed)
    return {"mlflowRunId": mlflow_run_id, "modelUri": model_uri}


def evaluate_step(
    settings: Settings, cfg: PipelineConfig, path: str, mlflow_run_id: str, model_uri: str
) -> dict[str, Any]:
    """The held-out metrics, the champion's, and the gate's decision: ``register`` or ``reject``."""
    model = registry.load_model(settings, model_uri)
    metrics = evaluate(model, storage.read_parquet(Path(path)), cfg)
    registry.log_metrics(settings, mlflow_run_id, metrics)
    current = registry.champion(settings, cfg.registry.model_name, cfg.registry.alias)
    decision = decide(
        metrics, cfg.gate.thresholds, cfg.gate.primary_metric, current[1] if current else None, cfg.gate.min_improvement
    )
    log.info(
        "evaluate mlflow_run=%s metrics=%s decision=%s %s", mlflow_run_id, metrics, decision.outcome, decision.reasons
    )
    return {
        "decision": decision.outcome,
        "reasons": list(decision.reasons),
        "metrics": metrics,
        "champion": current[1] if current else None,
        "championVersion": current[0] if current else "",
    }


def register_step(
    settings: Settings,
    cfg: PipelineConfig,
    mlflow_run_id: str,
    model_uri: str,
    metrics: dict[str, float],
    champion: dict[str, float] | None,
    reasons: list[str],
    data_sha256: str,
) -> dict[str, Any]:
    """Register the model as the new champion and write its model card."""
    name = cfg.registry.model_name
    tags = {"seed": str(cfg.model.seed), "config_digest": cfg.digest(), "data_sha256": data_sha256}
    version = registry.register(settings, model_uri, mlflow_run_id, name, cfg.registry.alias, metrics, tags)
    card = model_card.render(cfg, version, mlflow_run_id, metrics, champion, data_sha256, reasons)
    path = storage.write_text(settings.card_dir() / f"{name}-v{version}.md", card)
    registry.log_card(settings, mlflow_run_id, path)
    log.info("register model=%s version=%s alias=%s card=%s", name, version, cfg.registry.alias, path)
    return {"version": version, "modelCard": str(path)}


def predict_step(settings: Settings, cfg: PipelineConfig, run_id: str, run_date: str) -> dict[str, Any]:
    """Score the rows to score with the champion, as the date's predictions partition. With no champion yet there
    is nothing to score with: the step says so and the run completes."""
    run_date = storage.run_date(run_date)
    current = registry.champion(settings, cfg.registry.model_name, cfg.registry.alias)
    if current is None:
        storage.remove_work(settings.data_dir, run_id)
        return {"skipped": f"no {cfg.registry.alias} model of {cfg.registry.model_name} yet", "rows": 0}
    version, _ = current
    model = registry.load_model(settings, f"models:/{cfg.registry.model_name}@{cfg.registry.alias}")
    rows = prepare(read_csv(cfg.data.score_source.read_bytes()), cfg, labelled=False)
    scored = predict(model, build_features(rows, cfg), cfg, version)
    partition = storage.publish_partition(settings.data_dir / "predictions", run_date, run_id, scored)
    storage.remove_work(settings.data_dir, run_id)
    log.info("predict run=%s model_version=%s rows=%d partition=%s", run_id, version, scored.height, partition)
    return {"partition": str(partition), "rows": scored.height, "modelVersion": version}


def run_all(settings: Settings, cfg: PipelineConfig, run_date: str, run_id: str) -> dict[str, Any]:
    """Every step in the workflow's order (workflows/ml_pipeline.json), the gate's SWITCH included."""
    prepared = prepare_step(settings, cfg, run_id)
    built = features_step(settings, cfg, run_id, prepared["path"])
    trained = train_step(settings, cfg, run_id, built["path"], prepared["dataSha256"])
    judged = evaluate_step(settings, cfg, built["path"], trained["mlflowRunId"], trained["modelUri"])
    registered: dict[str, Any] = {}
    if judged["decision"] == "register":
        registered = register_step(
            settings,
            cfg,
            trained["mlflowRunId"],
            trained["modelUri"],
            judged["metrics"],
            judged["champion"],
            judged["reasons"],
            prepared["dataSha256"],
        )
    predicted = predict_step(settings, cfg, run_id, run_date)
    return {
        "decision": judged["decision"],
        "reasons": judged["reasons"],
        "metrics": judged["metrics"],
        "version": registered.get("version", ""),
        "modelCard": registered.get("modelCard", ""),
        "predictions": predicted,
    }
