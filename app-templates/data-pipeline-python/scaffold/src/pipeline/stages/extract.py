"""Extract: one date's source bytes (CSV) into a frame with the source's declared columns and types."""

from __future__ import annotations

import io

import polars as pl

from pipeline import contracts


def extract(source: bytes) -> pl.DataFrame:
    """The orders in ``source``, read with the raw schema (a missing value is null) and checked against RAW_ORDERS.

    A file whose header is not the raw schema's columns is refused: the source changed, and the contract must
    change with it, in contracts.py.
    """
    header = source.split(b"\n", 1)[0].decode("utf-8").strip().split(",")
    if header != list(contracts.RAW_SCHEMA.names()):
        raise contracts.ContractError(
            f"raw_orders contract broken: the header is {header}, expected {list(contracts.RAW_SCHEMA.names())}"
        )
    try:
        frame = pl.read_csv(io.BytesIO(source), schema=contracts.RAW_SCHEMA)
    except pl.exceptions.ComputeError as e:
        raise contracts.ContractError(f"raw_orders contract broken: a value does not parse as its type: {e}") from e
    return contracts.check(contracts.RAW_ORDERS, frame)
