"""Transform: the valid orders into daily revenue per country and currency, in SQL on DuckDB."""

from __future__ import annotations

import duckdb
import polars as pl

from pipeline import contracts

# Cancelled orders count nowhere; a refund is subtracted on the day it is recorded. Every aggregate is cast to
# BIGINT: DuckDB sums BIGINT into HUGEINT, which the output contract does not allow.
DAILY_REVENUE_SQL = """
SELECT
    order_date,
    country,
    currency,
    CAST(count(CASE WHEN status = 'paid' THEN 1 END) AS BIGINT) AS orders,
    CAST(count(CASE WHEN status = 'refunded' THEN 1 END) AS BIGINT) AS refunds,
    CAST(sum(CASE WHEN status = 'paid' THEN amount_cents ELSE 0 END) AS BIGINT) AS gross_cents,
    CAST(sum(CASE WHEN status = 'refunded' THEN amount_cents ELSE 0 END) AS BIGINT) AS refunded_cents,
    CAST(sum(CASE WHEN status = 'paid' THEN amount_cents WHEN status = 'refunded' THEN -amount_cents ELSE 0 END)
         AS BIGINT) AS net_cents,
    CAST(count(DISTINCT CASE WHEN status = 'paid' THEN customer_id END) AS BIGINT) AS customers
FROM valid_orders
WHERE status IN ('paid', 'refunded')
GROUP BY order_date, country, currency
ORDER BY order_date, country, currency
"""


def transform(valid: pl.DataFrame) -> pl.DataFrame:
    """Daily revenue from ``valid`` (a VALID_ORDERS frame), checked against DAILY_REVENUE."""
    contracts.check(contracts.VALID_ORDERS, valid)
    with duckdb.connect() as con:
        con.register("valid_orders", valid.to_arrow())
        out = con.execute(DAILY_REVENUE_SQL).pl()
    return contracts.check(contracts.DAILY_REVENUE, out)
