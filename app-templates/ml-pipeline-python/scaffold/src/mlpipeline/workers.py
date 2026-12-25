"""The workers: thin @worker_task wrappers over the steps. Each name matches workflows/tasks/<name>.json.

Bad data or a bad config (DataError, a config that does not validate, a bad run date) fails the task as a terminal
error: a retry would fail the same way. Anything else (the MLflow store unreachable, a full disk) fails the
attempt, and the task definition's retries try again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from conductor.client.worker.exception import NonRetryableException
from conductor.client.worker.worker_task import worker_task
from pydantic import ValidationError

from mlpipeline import flow
from mlpipeline.config import PipelineConfig, Settings
from mlpipeline.errors import DataError


def _step(run: Callable[[Settings, PipelineConfig], dict[str, Any]], config: str) -> dict[str, Any]:
    try:
        settings = Settings()
        return run(settings, flow.config(settings, config))
    except (DataError, ValidationError, ValueError) as e:
        raise NonRetryableException(f"{type(e).__name__}: {e}") from e


@worker_task(task_definition_name="ml_prepare")
def ml_prepare(runId: str, config: str = "") -> dict[str, Any]:
    return _step(lambda s, c: flow.prepare_step(s, c, runId), config)


@worker_task(task_definition_name="ml_features")
def ml_features(runId: str, path: str, config: str = "") -> dict[str, Any]:
    return _step(lambda s, c: flow.features_step(s, c, runId, path), config)


@worker_task(task_definition_name="ml_train", lease_extend_enabled=True)
def ml_train(runId: str, path: str, dataSha256: str, config: str = "") -> dict[str, Any]:
    return _step(lambda s, c: flow.train_step(s, c, runId, path, dataSha256), config)


@worker_task(task_definition_name="ml_evaluate")
def ml_evaluate(path: str, mlflowRunId: str, modelUri: str, config: str = "") -> dict[str, Any]:
    return _step(lambda s, c: flow.evaluate_step(s, c, path, mlflowRunId, modelUri), config)


@worker_task(task_definition_name="ml_register")
def ml_register(
    mlflowRunId: str,
    modelUri: str,
    metrics: dict[str, float],
    reasons: list[str],
    dataSha256: str,
    champion: dict[str, float] | None = None,
    config: str = "",
) -> dict[str, Any]:
    return _step(
        lambda s, c: flow.register_step(s, c, mlflowRunId, modelUri, metrics, champion, reasons, dataSha256), config
    )


@worker_task(task_definition_name="ml_predict")
def ml_predict(runId: str, runDate: str, config: str = "") -> dict[str, Any]:
    return _step(lambda s, c: flow.predict_step(s, c, runId, runDate), config)
