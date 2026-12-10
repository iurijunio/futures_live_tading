from decimal import Decimal

import pytest
from domain.instruments import get_instrument
from domain.prices import INT64_MAX, decimal_price, scaled_price


@pytest.mark.parametrize(
    ("symbol", "price"),
    [
        ("MNQ", "20500.25"),
        ("MNQ", "20500.50"),
        ("MES", "5875.75"),
        ("MGC", "2650.10"),
    ],
)
def test_decimal_round_trip(symbol: str, price: str) -> None:
    instrument = get_instrument(symbol)
    original = Decimal(price)
    scaled = scaled_price(original, instrument)
    assert isinstance(scaled, int)
    assert decimal_price(scaled, instrument) == original


@pytest.mark.parametrize(
    ("symbol", "price"),
    [
        ("MNQ", "20500.10"),
        ("MES", "5875.20"),
        ("MGC", "2650.05"),
    ],
)
def test_price_off_tick_grid_is_rejected(symbol: str, price: str) -> None:
    with pytest.raises(ValueError, match="tick grid"):
        scaled_price(Decimal(price), get_instrument(symbol))


def test_float_price_is_rejected() -> None:
    with pytest.raises(TypeError, match="Decimal"):
        scaled_price(20500.25, get_instrument("MNQ"))


def test_scaled_price_outside_int64_is_rejected() -> None:
    with pytest.raises(ValueError, match="int64"):
        decimal_price(INT64_MAX + 1, get_instrument("MNQ"))
