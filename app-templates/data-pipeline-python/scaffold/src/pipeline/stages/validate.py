"""Validate: the raw orders split into the valid ones and the rejected ones, each rejected row with its reason."""

from __future__ import annotations

import polars as pl

from pipeline import contracts

_REQUIRED = ("order_id", "customer_id", "order_date", "country", "currency", "amount_cents", "status")


def reject_reason(run_date: str) -> pl.Expr:
    """The first rule a row breaks, or null. The rules are checked in order, so a row has one reason."""
    return (
        pl.when(pl.any_horizontal([pl.col(c).is_null() for c in _REQUIRED]))
        .then(pl.lit("a required value is missing"))
        .when(pl.col("amount_cents") < 0)
        .then(pl.lit("amount_cents is negative"))
        .when(~pl.col("status").is_in(contracts.STATUSES))
        .then(pl.lit("status is not one of " + ", ".join(contracts.STATUSES)))
        .when(~pl.col("currency").str.contains(r"^[A-Z]{3}$"))
        .then(pl.lit("currency is not an ISO 4217 code"))
        .when(~pl.col("country").str.contains(r"^[A-Z]{2}$"))
        .then(pl.lit("country is not an ISO 3166 alpha-2 code"))
        .when(pl.col("order_date") != run_date)
        .then(pl.lit(f"order_date is not the run date {run_date}"))
        .when(~pl.col("order_id").is_first_distinct())
        .then(pl.lit("duplicate order_id"))
        .otherwise(pl.lit(None, dtype=pl.String))
    )


def validate(raw: pl.DataFrame, run_date: str, max_reject_ratio: float) -> tuple[pl.DataFrame, pl.DataFrame]:
    """``(valid, rejected)``. More than ``max_reject_ratio`` of the rows rejected stops the run: a source that broken
    is a fault upstream, and publishing what is left would understate the day."""
    tagged = contracts.check(contracts.RAW_ORDERS, raw).with_columns(reject_reason(run_date).alias("reject_reason"))
    rejected = tagged.filter(pl.col("reject_reason").is_not_null())
    valid = tagged.filter(pl.col("reject_reason").is_null()).drop("reject_reason")
    ratio = rejected.height / tagged.height if tagged.height else 0.0
    if ratio > max_reject_ratio:
        reasons = rejected.group_by("reject_reason").len().sort("reject_reason").rows()
        raise contracts.ContractError(
            f"{rejected.height} of {tagged.height} rows rejected ({ratio:.0%}), more than the allowed "
            f"{max_reject_ratio:.0%}: {reasons}"
        )
    return (
        contracts.check(contracts.VALID_ORDERS, valid),
        contracts.check(contracts.REJECTED_ORDERS, rejected),
    )
