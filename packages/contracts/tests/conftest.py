from pathlib import Path

import pytest
from contracts.reference import load_reference
from domain.registry import Registry

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def registry() -> Registry:
    return load_reference(ROOT / "config" / "market").registry
