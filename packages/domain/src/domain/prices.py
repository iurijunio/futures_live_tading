from decimal import Decimal, localcontext

from domain.registry import Instrument

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1
PRICE_SCALE = 100


def scaled_price(price: Decimal, instrument: Instrument) -> int:
    if not isinstance(price, Decimal):
        raise TypeError("price must be a Decimal")
    if not price.is_finite():
        raise ValueError("price must be finite")
    with localcontext() as context:
        context.prec = 40
        scaled = price * PRICE_SCALE
    if scaled != scaled.to_integral_value():
        raise ValueError("price is finer than the price scale")
    value = int(scaled)
    check_scaled_price(value, instrument)
    return value


def decimal_price(scaled: int, instrument: Instrument) -> Decimal:
    if not isinstance(scaled, int) or isinstance(scaled, bool):
        raise TypeError("scaled price must be an int")
    check_scaled_price(scaled, instrument)
    return Decimal(scaled) / PRICE_SCALE


def check_scaled_price(scaled: int, instrument: Instrument) -> None:
    if not INT64_MIN <= scaled <= INT64_MAX:
        raise ValueError("scaled price is outside the int64 range")
    tick = int(instrument.tick_size * PRICE_SCALE)
    if scaled % tick:
        raise ValueError("price is off the instrument tick grid")
