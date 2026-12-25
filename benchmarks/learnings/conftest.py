import shutil
import sys

import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workers"))


def pytest_addoption(parser):
    parser.addoption("--require-lift", action="store_true", help="Fail even a saturated unpromoted candidate")
    parser.addoption("--learning-evidence", help="Directory for the synthetic artifacts and scores")


@pytest.fixture(autouse=True)
def preserve_evidence(request, tmp_path, pytestconfig):
    yield
    destination = pytestconfig.getoption("--learning-evidence")
    if destination and any(tmp_path.iterdir()):
        case = getattr(request.node, "callspec", None)
        name = case.id if case else request.node.originalname
        shutil.copytree(tmp_path, Path(destination) / name)
