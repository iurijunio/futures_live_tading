from dataclasses import dataclass
from decimal import Decimal

PRICE_SCALE = 100


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    tick_size: Decimal
    point_value: Decimal
    price_scale: int = PRICE_SCALE


class UnknownInstrumentError(KeyError):
    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        super().__init__(f"unknown instrument: {symbol}")


INSTRUMENTS: dict[str, Instrument] = {
    "MNQ": Instrument(symbol="MNQ", tick_size=Decimal("0.25"), point_value=Decimal(2)),
    "MES": Instrument(symbol="MES", tick_size=Decimal("0.25"), point_value=Decimal(5)),
    "MGC": Instrument(symbol="MGC", tick_size=Decimal("0.10"), point_value=Decimal(10)),
}


def get_instrument(symbol: str) -> Instrument:
    try:
        return INSTRUMENTS[symbol]
    except KeyError as exc:
        raise UnknownInstrumentError(symbol) from exc
