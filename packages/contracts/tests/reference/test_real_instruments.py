from decimal import Decimal
from pathlib import Path

import pytest
from contracts.reference import load_reference
from domain.registry import Registry, UnknownSymbolError

ROOT = Path(__file__).resolve().parents[4]
MARKET_DIR = ROOT / "config" / "market"


@pytest.fixture(scope="module")
def registry() -> Registry:
    return load_reference(MARKET_DIR).registry


@pytest.mark.parametrize(
    ("symbol", "tick_size", "point_value", "calendar_group"),
    [
        ("MNQ", "0.25", "2", "equity_index"),
        ("MES", "0.25", "5", "equity_index"),
        ("MGC", "0.10", "10", "metals"),
    ],
)
def test_real_instrument_facts(
    registry: Registry,
    symbol: str,
    tick_size: str,
    point_value: str,
    calendar_group: str,
) -> None:
    instrument = registry.get(symbol)

    assert instrument.tick_size == Decimal(tick_size)
    assert instrument.point_value == Decimal(point_value)
    assert instrument.calendar_group == calendar_group


def test_unknown_symbol_is_a_typed_error(registry: Registry) -> None:
    with pytest.raises(UnknownSymbolError) as error:
        registry.get("UNKNOWN")

    assert error.value.symbol == "UNKNOWN"
