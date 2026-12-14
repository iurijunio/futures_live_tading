from pathlib import Path

import pytest
from contracts.reference import ReferenceData
from daily_support import make_daily_market


@pytest.fixture
def daily_reference(tmp_path: Path) -> ReferenceData:
    return make_daily_market(tmp_path / "market")
