import polars as pl
import pytest
from polars.testing import assert_frame_equal

from pipeline import contracts
from pipeline.stages import extract, transform, validate
from tests.conftest import FIXTURES, RUN_DATE


def test_validate_rejects_each_broken_row_with_the_rule_it_breaks(source: bytes) -> None:
    valid, rejected = validate(extract(source), RUN_DATE, max_reject_ratio=0.5)
    assert valid.height == 11
    reasons = dict(rejected.select("order_id", "reject_reason").iter_rows())
    assert reasons == {
        "o-1006": "duplicate order_id",
        "o-1011": "currency is not an ISO 4217 code",
        "o-1012": "amount_cents is negative",
        "o-1013": f"order_date is not the run date {RUN_DATE}",
        "o-1014": "a required value is missing",
    }
    assert valid.filter(pl.col("order_id") == "o-1006").height == 1, "the first copy of a duplicate is kept"


def test_validate_stops_the_run_when_more_rows_are_rejected_than_allowed(source: bytes) -> None:
    with pytest.raises(contracts.ContractError, match="5 of 16 rows rejected"):
        validate(extract(source), RUN_DATE, max_reject_ratio=0.1)


def test_the_transform_produces_the_golden_daily_revenue(source: bytes) -> None:
    valid, _ = validate(extract(source), RUN_DATE, max_reject_ratio=0.5)
    golden = pl.read_csv(
        FIXTURES / "golden" / f"daily_revenue_{RUN_DATE}.csv",
        schema_overrides={"order_date": pl.String},
    )
    assert_frame_equal(transform(valid), golden)


def test_a_day_with_no_orders_produces_an_empty_revenue_frame_of_the_right_shape() -> None:
    header = ",".join(contracts.RAW_SCHEMA.names()).encode() + b"\n"
    valid, rejected = validate(extract(header), RUN_DATE, max_reject_ratio=0.0)
    revenue = transform(valid)
    assert revenue.height == 0 and rejected.height == 0
    assert list(revenue.columns) == list(contracts.DAILY_REVENUE.columns)
