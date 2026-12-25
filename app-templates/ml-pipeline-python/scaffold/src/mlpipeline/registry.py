"""MLflow: the tracking store, the training runs and the model registry.

Everything MLflow is here, so the stages never touch it. The champion is the registered model version that carries
the config's alias (``champion``). Its metrics are stored as tags on that version, so the gate reads them from the
registry without needing the run that trained it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import mlflow
import mlflow.sklearn
from mlflow.exceptions import MlflowException
from mlflow.models import infer_signature
from mlflow.tracking import MlflowClient
from sklearn.ensemble import RandomForestClassifier

from mlpipeline.config import Settings

METRIC_TAG = "metric."


def connect(settings: Settings) -> MlflowClient:
    uri = settings.tracking_uri()
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    client = MlflowClient(tracking_uri=uri, registry_uri=uri)
    remote = uri.startswith(("http://", "https://"))
    if not remote and client.get_experiment_by_name(settings.mlflow_experiment) is None:
        # A database store would put the models under the working directory (./mlruns): keep them in DATA_DIR.
        client.create_experiment(settings.mlflow_experiment, artifact_location=settings.artifact_location())
    mlflow.set_experiment(settings.mlflow_experiment)
    return client


def log_training(
    settings: Settings, model: Any, sample: Any, params: Mapping[str, Any], tags: Mapping[str, str]
) -> tuple[str, str]:
    """Log a trained model as a new MLflow run: ``(run_id, model_uri)``."""
    connect(settings)
    with mlflow.start_run(run_name=tags.get("pipeline_run_id")) as run:
        mlflow.log_params(dict(params))
        mlflow.set_tags(dict(tags))
        info = mlflow.sklearn.log_model(
            model,
            name="model",
            signature=infer_signature(sample, model.predict_proba(sample)[:, 1]),
            # Only our locally fitted forest needs skops to serialize native tree nodes.
            skops_trusted_types=["sklearn.tree._tree.Tree"] if isinstance(model, RandomForestClassifier) else [],
        )
        return run.info.run_id, str(info.model_uri)


def load_model(settings: Settings, model_uri: str) -> Any:
    connect(settings)
    return mlflow.sklearn.load_model(model_uri)


def log_metrics(settings: Settings, run_id: str, metrics: Mapping[str, float]) -> None:
    client = connect(settings)
    for name, value in metrics.items():
        client.log_metric(run_id, name, value)


def champion(settings: Settings, model_name: str, alias: str) -> tuple[str, dict[str, float]] | None:
    """``(version, metrics)`` of the model version holding ``alias``, or None while there is none."""
    client = connect(settings)
    try:
        version = client.get_model_version_by_alias(model_name, alias)
    except MlflowException:
        return None
    metrics = {k[len(METRIC_TAG) :]: float(v) for k, v in (version.tags or {}).items() if k.startswith(METRIC_TAG)}
    return str(version.version), metrics


def register(
    settings: Settings,
    model_uri: str,
    run_id: str,
    model_name: str,
    alias: str,
    metrics: Mapping[str, float],
    tags: Mapping[str, str],
) -> str:
    """Register ``model_uri`` as a new version of ``model_name``, tag it with its metrics and move ``alias`` to it."""
    client = connect(settings)
    # A file or database store registers synchronously: nothing to wait for (await_registration_for=0).
    version = mlflow.register_model(model_uri, model_name, await_registration_for=0)
    for name, metric in metrics.items():
        client.set_model_version_tag(model_name, version.version, f"{METRIC_TAG}{name}", str(metric))
    for key, value in {**tags, "run_id": run_id}.items():
        client.set_model_version_tag(model_name, version.version, key, value)
    client.set_registered_model_alias(model_name, alias, version.version)
    return str(version.version)


def log_card(settings: Settings, run_id: str, card: Path) -> None:
    connect(settings).log_artifact(run_id, str(card), artifact_path="model_card")
