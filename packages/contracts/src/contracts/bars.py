import re
from typing import Literal

import msgspec
from domain.prices import check_scaled_price
from domain.registry import Registry, UnknownSymbolError

from contracts.errors import InvalidBarError, UnknownSchemaVersionError

SCHEMA_VERSION = 2
BAR_LIVE = "live"
BAR_HISTORY = "history"
BarSource = Literal["live", "history"]
EXPIRY_PATTERN = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])")
PRICE_FIELDS = ("open", "high", "low", "close")


class SchemaHeader(msgspec.Struct, frozen=True):
    schema_version: int


class BarMessage(msgspec.Struct, frozen=True):
    """`ts` is the bar open time in UTC epoch nanoseconds; `open`, `high`, `low`
    and `close` are int64 prices x100. `source` is `live` or `history`.
    """

    schema_version: int
    symbol: str
    expiry: str
    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int
    source: BarSource


def validate_bar(bar: BarMessage, registry: Registry) -> None:
    if bar.schema_version != SCHEMA_VERSION:
        raise UnknownSchemaVersionError(bar.schema_version)
    if EXPIRY_PATTERN.fullmatch(bar.expiry) is None:
        raise InvalidBarError(f"expiry must be YYYY-MM: {bar.expiry!r}")
    if bar.volume < 0:
        raise InvalidBarError(f"negative volume: {bar.volume}")
    try:
        instrument = registry.get(bar.symbol)
    except UnknownSymbolError as exc:
        raise InvalidBarError(str(exc)) from exc
    for name in PRICE_FIELDS:
        price = getattr(bar, name)
        try:
            check_scaled_price(price, instrument)
        except ValueError as exc:
            raise InvalidBarError(f"{name}: {exc}") from exc
    highest = max(bar.open, bar.close)
    lowest = min(bar.open, bar.close)
    if bar.high < highest or bar.low > lowest or bar.high < bar.low:
        raise InvalidBarError("incoherent OHLC")


def encode_bar(bar: BarMessage, registry: Registry) -> bytes:
    validate_bar(bar, registry)
    return msgspec.json.encode(bar)


def decode_bar(payload: bytes, registry: Registry) -> BarMessage:
    header = msgspec.json.decode(payload, type=SchemaHeader)
    if header.schema_version != SCHEMA_VERSION:
        raise UnknownSchemaVersionError(header.schema_version)
    bar = msgspec.json.decode(payload, type=BarMessage)
    validate_bar(bar, registry)
    return bar
