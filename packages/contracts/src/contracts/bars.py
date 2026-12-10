import msgspec

from contracts.errors import UnknownSchemaVersionError

SCHEMA_VERSION = 1


class SchemaHeader(msgspec.Struct, frozen=True):
    schema_version: int


class BarMessage(msgspec.Struct, frozen=True):
    """`ts` is the bar open time in UTC epoch nanoseconds; `open`, `high`, `low`
    and `close` are int64 prices x100.
    """

    schema_version: int
    symbol: str
    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int


def encode_bar(bar: BarMessage) -> bytes:
    if bar.schema_version != SCHEMA_VERSION:
        raise UnknownSchemaVersionError(bar.schema_version)
    return msgspec.json.encode(bar)


def decode_bar(payload: bytes) -> BarMessage:
    header = msgspec.json.decode(payload, type=SchemaHeader)
    if header.schema_version != SCHEMA_VERSION:
        raise UnknownSchemaVersionError(header.schema_version)
    return msgspec.json.decode(payload, type=BarMessage)
