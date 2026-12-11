from dataclasses import replace
from datetime import time
from decimal import Decimal

import pytest
from domain.registry import CheckThresholds, Instrument, Registry, UnknownSymbolError

CHECKS = CheckThresholds(10, 60, 10, 20, 5, Decimal("0.05"))


def make_instrument(symbol: str) -> Instrument:
    return Instrument(
        symbol=symbol,
        tick_size=Decimal("0.25"),
        point_value=Decimal("2"),
        calendar_group="equity_index",
        listed_months=(3, 6, 9, 12),
        expiry_rule="third_friday",
        expiry_time=time(9, 30),
        expiry_time_checked=True,
        checks=CHECKS,
    )


@pytest.mark.parametrize(
    ("symbol", "tick_size", "point_value"),
    [
        ("MNQ", "0.25", "2"),
        ("MES", "0.25", "5"),
        ("MGC", "0.10", "10"),
    ],
)
def test_instrument_spec(symbol: str, tick_size: str, point_value: str) -> None:
    instrument = replace(
        make_instrument(symbol),
        tick_size=Decimal(tick_size),
        point_value=Decimal(point_value),
    )

    assert instrument.symbol == symbol
    assert instrument.tick_size == Decimal(tick_size)
    assert instrument.point_value == Decimal(point_value)


def test_instrument_is_frozen() -> None:
    instrument = make_instrument("TEST")
    with pytest.raises(AttributeError):
        instrument.symbol = "OTHER"  # type: ignore[misc]


def test_registry_finds_instruments_by_symbol() -> None:
    registry = Registry({"TEST": make_instrument("TEST")})

    assert registry.symbols() == ("TEST",)
    assert registry.get("TEST").tick_size == Decimal("0.25")
    assert registry.get("TEST").checks.final_day_change_limit == Decimal("0.05")


def test_registry_rejects_an_unknown_symbol() -> None:
    registry = Registry({})

    with pytest.raises(UnknownSymbolError, match="unknown instrument"):
        registry.get("MISSING")
