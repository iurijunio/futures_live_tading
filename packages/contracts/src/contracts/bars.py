import msgspec

from contracts.errors import UnknownSchemaVersionError

SCHEMA_VERSION = 1


class BarMessage(msgspec.Struct, frozen=True):
    schema_version: int
    symbol: str
    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int


def encode_bar(bar: BarMessage) -> bytes:
    return msgspec.json.encode(bar)


def decode_bar(payload: bytes) -> BarMessage:
    bar = msgspec.json.decode(payload, type=BarMessage)
    if bar.schema_version != SCHEMA_VERSION:
        raise UnknownSchemaVersionError(bar.schema_version)
    return bar
