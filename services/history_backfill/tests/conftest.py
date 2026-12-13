from pathlib import Path

import pytest
from backfill_support import make_market, reference_from
from contracts.reference import ReferenceData


@pytest.fixture
def market_dir(tmp_path: Path) -> Path:
    return make_market(tmp_path / "market")


@pytest.fixture
def reference(market_dir: Path) -> ReferenceData:
    return reference_from(market_dir)
