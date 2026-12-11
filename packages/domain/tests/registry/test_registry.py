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


def test_registry_finds_instruments_by_symbol() -> None:
    registry = Registry({"TEST": make_instrument("TEST")})

    assert registry.symbols() == ("TEST",)
    assert registry.get("TEST").tick_size == Decimal("0.25")
    assert registry.get("TEST").checks.final_day_change_limit == Decimal("0.05")


def test_registry_rejects_an_unknown_symbol() -> None:
    registry = Registry({})

    with pytest.raises(UnknownSymbolError, match="unknown instrument"):
        registry.get("MISSING")
