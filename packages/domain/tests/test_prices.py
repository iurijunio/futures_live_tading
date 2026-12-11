from dataclasses import replace
from datetime import time
from decimal import Decimal

import pytest
from domain.prices import INT64_MAX, PRICE_SCALE, decimal_price, scaled_price
from domain.registry import CheckThresholds, Instrument, Registry

BASE = Instrument(
    symbol="TEST",
    tick_size=Decimal("0.25"),
    point_value=Decimal("2"),
    calendar_group="equity_index",
    listed_months=(3,),
    expiry_rule="third_friday",
    expiry_time=time(9, 30),
    expiry_time_checked=True,
    checks=CheckThresholds(10, 60, 10, 20, 5, Decimal("0.05")),
)


def registry_for(symbol: str, tick_size: str) -> Registry:
    instrument = replace(BASE, symbol=symbol, tick_size=Decimal(tick_size))
    return Registry({symbol: instrument})


@pytest.mark.parametrize(
    ("symbol", "tick_size", "price"),
    [
        ("MNQ", "0.25", "20500.25"),
        ("MNQ", "0.25", "20500.50"),
        ("MES", "0.25", "5875.75"),
        ("MGC", "0.10", "2650.10"),
    ],
)
def test_decimal_round_trip(symbol: str, tick_size: str, price: str) -> None:
    instrument = registry_for(symbol, tick_size).get(symbol)
    original = Decimal(price)
    scaled = scaled_price(original, instrument)
    assert isinstance(scaled, int)
    assert scaled == original * PRICE_SCALE
    assert decimal_price(scaled, instrument) == original


@pytest.mark.parametrize(
    ("symbol", "tick_size", "price"),
    [
        ("MNQ", "0.25", "20500.10"),
        ("MES", "0.25", "5875.20"),
        ("MGC", "0.10", "2650.05"),
    ],
)
def test_price_off_tick_grid_is_rejected(symbol: str, tick_size: str, price: str) -> None:
    with pytest.raises(ValueError, match="tick grid"):
        scaled_price(Decimal(price), registry_for(symbol, tick_size).get(symbol))


def test_float_price_is_rejected() -> None:
    with pytest.raises(TypeError, match="Decimal"):
        scaled_price(20500.25, registry_for("MNQ", "0.25").get("MNQ"))


def test_scaled_price_outside_int64_is_rejected() -> None:
    with pytest.raises(ValueError, match="int64"):
        decimal_price(INT64_MAX + 1, registry_for("MNQ", "0.25").get("MNQ"))
