from pathlib import Path

import pytest
from backfill_support import make_market, reference_from
from contracts.reference import ReferenceData


@pytest.fixture
def load_reference(tmp_path: Path) -> ReferenceData:
    return reference_from(make_market(tmp_path / "market", months=(1, 4)))
