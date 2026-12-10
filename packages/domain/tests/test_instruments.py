from decimal import Decimal

import pytest
from domain.instruments import PRICE_SCALE, UnknownInstrumentError, get_instrument


@pytest.mark.parametrize(
    ("symbol", "tick_size", "point_value"),
    [
        ("MNQ", "0.25", "2"),
        ("MES", "0.25", "5"),
        ("MGC", "0.10", "10"),
    ],
)
def test_instrument_spec(symbol: str, tick_size: str, point_value: str) -> None:
    instrument = get_instrument(symbol)
    assert instrument.symbol == symbol
    assert instrument.tick_size == Decimal(tick_size)
    assert instrument.point_value == Decimal(point_value)
    assert instrument.price_scale == PRICE_SCALE


def test_instrument_is_frozen() -> None:
    instrument = get_instrument("MNQ")
    with pytest.raises(AttributeError):
        instrument.symbol = "MES"  # type: ignore[misc]


def test_unknown_symbol_is_a_typed_error() -> None:
    with pytest.raises(UnknownInstrumentError) as error:
        get_instrument("NQ")
    assert error.value.symbol == "NQ"
