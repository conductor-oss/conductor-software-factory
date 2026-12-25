"""Analytics over the published partitions, in DuckDB: what a downstream reader of the warehouse runs."""

from __future__ import annotations

from pathlib import Path

import duckdb
import polars as pl

from pipeline import storage


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def net_revenue_by_currency(data_dir: Path, first: str, last: str) -> pl.DataFrame:
    """Net revenue per currency over the published dates ``first``..``last`` (inclusive)."""
    pattern = str(storage.table_dir(data_dir, "daily_revenue") / "date=*" / storage.PART)
    with duckdb.connect() as con:
        # A view over every published partition; hidden staging folders (".staging-...") never match `date=*`.
        con.execute(f"CREATE VIEW daily_revenue AS SELECT * FROM read_parquet({_literal(pattern)})")
        return con.execute(
            "SELECT currency, CAST(sum(net_cents) AS BIGINT) AS net_cents, CAST(sum(orders) AS BIGINT) AS orders "
            "FROM daily_revenue WHERE order_date BETWEEN ? AND ? GROUP BY currency ORDER BY currency",
            [first, last],
        ).pl()
