from pathlib import Path

import pytest

from pipeline.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"
RUN_DATE = "2026-01-15"


@pytest.fixture
def source() -> bytes:
    return (FIXTURES / "orders" / f"orders_{RUN_DATE}.csv").read_bytes()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # The fixture rejects 5 of its 16 rows on purpose (one per rule), so it runs with a ratio that allows them.
    return Settings(source_dir=FIXTURES / "orders", data_dir=tmp_path / "data", max_reject_ratio=0.5)
