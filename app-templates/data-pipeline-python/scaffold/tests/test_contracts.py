import polars as pl
import pytest

from pipeline import contracts
from pipeline.stages import extract, transform, validate
from tests.conftest import RUN_DATE


def test_extract_reads_the_source_with_the_raw_schema(source: bytes) -> None:
    raw = extract(source)
    assert raw.schema == contracts.RAW_SCHEMA
    assert raw.height == 16
    assert raw.filter(pl.col("customer_id").is_null()).height == 1, "an empty field is read as null"


def test_a_source_whose_columns_changed_is_refused_at_extract() -> None:
    with pytest.raises(contracts.ContractError, match="header"):
        extract(b"order_id,customer,order_date\no-1,c-1,2026-01-15\n")


def test_a_value_that_does_not_parse_as_its_type_is_refused_at_extract(source: bytes) -> None:
    broken = source.replace(b"DE,EUR,2500,paid", b"DE,EUR,twenty-five,paid", 1)
    with pytest.raises(contracts.ContractError, match="raw_orders"):
        extract(broken)


def test_the_valid_contract_refuses_a_negative_amount_and_a_duplicate_order(source: bytes) -> None:
    valid, _ = validate(extract(source), RUN_DATE, max_reject_ratio=0.5)
    negative = valid.with_columns(pl.lit(-1, dtype=pl.Int64).alias("amount_cents"))
    with pytest.raises(contracts.ContractError, match="valid_orders"):
        contracts.check(contracts.VALID_ORDERS, negative)
    with pytest.raises(contracts.ContractError, match="valid_orders"):
        contracts.check(contracts.VALID_ORDERS, pl.concat([valid, valid.head(1)]))


def test_the_revenue_contract_refuses_two_rows_for_one_day_country_and_currency(source: bytes) -> None:
    valid, _ = validate(extract(source), RUN_DATE, max_reject_ratio=0.5)
    revenue = transform(valid)
    with pytest.raises(contracts.ContractError, match="daily_revenue"):
        contracts.check(contracts.DAILY_REVENUE, pl.concat([revenue, revenue.head(1)]))
