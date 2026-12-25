"""The data contracts: one Pandera schema per stage boundary, the only definition of each frame's shape and rules.

A frame is checked when it leaves a stage (``check``). A broken contract is a fact about the data, not a fault a
retry can clear, so the workers report it as a terminal error.
"""

from __future__ import annotations

import pandera.polars as pa
import polars as pl
from pandera.errors import SchemaError, SchemaErrors

CONTRACTS_VERSION = "1"
STATUSES = ("paid", "refunded", "cancelled")

# The source file's columns, in order, and the type each is read as: a file with other columns is refused at extract.
# Kept as dtype classes: Pandera's polars Column takes a dtype class, while pl.Schema holds instances.
RAW_TYPES: dict[str, type[pl.DataType]] = {
    "order_id": pl.String,
    "customer_id": pl.String,
    "order_date": pl.String,
    "country": pl.String,
    "currency": pl.String,
    "amount_cents": pl.Int64,
    "status": pl.String,
}
RAW_SCHEMA = pl.Schema(RAW_TYPES)

_ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"


class ContractError(Exception):
    """A frame broke its contract, or a run's data cannot be processed as it is."""


# What extract produces: the source's columns and types. Values are not judged here; validate does that.
RAW_ORDERS = pa.DataFrameSchema(
    {name: pa.Column(dtype, nullable=True) for name, dtype in RAW_TYPES.items()},
    strict=True,
    name="raw_orders",
)

# What validate keeps: every rule an order must meet to be counted.
VALID_ORDERS = pa.DataFrameSchema(
    {
        "order_id": pa.Column(pl.String, unique=True),
        "customer_id": pa.Column(pl.String),
        "order_date": pa.Column(pl.String, pa.Check.str_matches(_ISO_DATE)),
        "country": pa.Column(pl.String, pa.Check.str_matches(r"^[A-Z]{2}$")),
        "currency": pa.Column(pl.String, pa.Check.str_matches(r"^[A-Z]{3}$")),
        "amount_cents": pa.Column(pl.Int64, pa.Check.ge(0)),
        "status": pa.Column(pl.String, pa.Check.isin(list(STATUSES))),
    },
    strict=True,
    name="valid_orders",
)

# What validate sets aside: the raw row as it came, and why it was refused.
REJECTED_ORDERS = pa.DataFrameSchema(
    {
        **{name: pa.Column(dtype, nullable=True) for name, dtype in RAW_TYPES.items()},
        "reject_reason": pa.Column(pl.String),
    },
    strict=True,
    name="rejected_orders",
)

# What transform produces: one row per day, country and currency.
DAILY_REVENUE = pa.DataFrameSchema(
    {
        "order_date": pa.Column(pl.String, pa.Check.str_matches(_ISO_DATE)),
        "country": pa.Column(pl.String, pa.Check.str_matches(r"^[A-Z]{2}$")),
        "currency": pa.Column(pl.String, pa.Check.str_matches(r"^[A-Z]{3}$")),
        "orders": pa.Column(pl.Int64, pa.Check.ge(0)),
        "refunds": pa.Column(pl.Int64, pa.Check.ge(0)),
        "gross_cents": pa.Column(pl.Int64, pa.Check.ge(0)),
        "refunded_cents": pa.Column(pl.Int64, pa.Check.ge(0)),
        "net_cents": pa.Column(pl.Int64),
        "customers": pa.Column(pl.Int64, pa.Check.ge(0)),
    },
    strict=True,
    unique=["order_date", "country", "currency"],
    name="daily_revenue",
)


def check(schema: pa.DataFrameSchema, frame: pl.DataFrame) -> pl.DataFrame:
    """``frame`` if it keeps ``schema``; else a ContractError naming every failure (lazy: all, not the first)."""
    try:
        return schema.validate(frame, lazy=True)
    except (SchemaErrors, SchemaError) as e:
        raise ContractError(f"{schema.name} contract broken: {e}") from e
