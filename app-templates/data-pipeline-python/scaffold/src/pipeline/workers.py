"""The workers: thin @worker_task wrappers over the steps. Each name matches workflows/tasks/<name>.json.

A broken contract or a bad run date is a fact about the data, so it fails the task as a terminal error
(NonRetryableException): a retry would only fail again. Anything else (a source file not there yet, a full disk)
fails the attempt, and the task definition's retries try again.
"""

from __future__ import annotations

from typing import Any

from conductor.client.worker.exception import NonRetryableException
from conductor.client.worker.worker_task import worker_task

from pipeline import flow
from pipeline.config import Settings
from pipeline.contracts import ContractError


def _terminal(e: Exception) -> NonRetryableException:
    return NonRetryableException(f"{type(e).__name__}: {e}")


@worker_task(task_definition_name="orders_extract")
def orders_extract(runDate: str, runId: str) -> dict[str, Any]:
    try:
        return flow.extract_step(Settings.from_env(), runDate, runId)
    except (ContractError, ValueError) as e:
        raise _terminal(e) from e


@worker_task(task_definition_name="orders_validate")
def orders_validate(runDate: str, runId: str, path: str) -> dict[str, Any]:
    try:
        return flow.validate_step(Settings.from_env(), runDate, runId, path)
    except (ContractError, ValueError) as e:
        raise _terminal(e) from e


@worker_task(task_definition_name="orders_transform")
def orders_transform(runId: str, path: str) -> dict[str, Any]:
    try:
        return flow.transform_step(Settings.from_env(), runId, path)
    except ContractError as e:
        raise _terminal(e) from e


@worker_task(task_definition_name="orders_load")
def orders_load(
    runDate: str,
    runId: str,
    path: str,
    rejectedPath: str,
    extract: dict[str, Any] | None = None,
    validate: dict[str, Any] | None = None,
    transform: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stages = {"extract": extract or {}, "validate": validate or {}, "transform": transform or {}}
    try:
        return flow.load_step(Settings.from_env(), runDate, runId, path, rejectedPath, stages)
    except (ContractError, ValueError) as e:
        raise _terminal(e) from e
