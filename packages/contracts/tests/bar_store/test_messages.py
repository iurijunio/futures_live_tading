from pathlib import Path

import msgspec
import pytest
from contracts.bar_store import (
    MAX_BARS_PER_BATCH,
    SCHEMA_VERSION,
    BatchTooLargeError,
    StoreErrorCode,
    UnknownStoreMessageTypeError,
    UnknownStoreVersionError,
    WriteBars,
    decode_message,
    encode_message,
)
from contracts.bars import BarMessage
from contracts.errors import InvalidBarError
from domain.batch_checks.models import NS_PER_MINUTE
from domain.prices import INT64_MAX
from domain.registry import Registry

FIXTURE = Path(__file__).parents[2] / "fixtures" / "bar_store" / "write_bars.json"
MAX_MESSAGE_BYTES = 1024 * 1024
LONG_CONNECTION = "c" * 200
NEXT_VERSION = SCHEMA_VERSION + 1


def sample_write(registry: Registry) -> WriteBars:
    message = decode_message(FIXTURE.read_bytes().strip(), registry)
    assert isinstance(message, WriteBars)
    return message


def make_bars(template: BarMessage, count: int) -> list[BarMessage]:
    return [
        msgspec.structs.replace(template, ts=template.ts + index * NS_PER_MINUTE) for index in range(count)
    ]


def max_price_bar(bar: BarMessage, registry: Registry) -> BarMessage:
    tick = int(registry.get(bar.symbol).tick_size * 100)
    price = INT64_MAX - INT64_MAX % tick
    return msgspec.structs.replace(bar, open=price, high=price, low=price, close=price)


def test_three_thousand_bars_encode_under_one_megabyte(registry: Registry) -> None:
    sample = sample_write(registry)
    record = msgspec.structs.replace(sample.fetch_record, connection=LONG_CONNECTION)
    message = msgspec.structs.replace(
        sample,
        fetch_record=record,
        bars=make_bars(max_price_bar(sample.bars[0], registry), MAX_BARS_PER_BATCH),
    )

    payload = encode_message(message, registry)
    decoded = decode_message(payload, registry)

    assert len(payload) < MAX_MESSAGE_BYTES
    assert isinstance(decoded, WriteBars)
    assert decoded == message
    assert decoded.fetch_record is not None
    assert len(decoded.fetch_record.connection) == len(LONG_CONNECTION)


def test_three_thousand_one_bars_are_rejected(registry: Registry) -> None:
    sample = sample_write(registry)
    count = MAX_BARS_PER_BATCH + 1
    message = msgspec.structs.replace(sample, bars=make_bars(sample.bars[0], count))

    with pytest.raises(BatchTooLargeError) as error:
        encode_message(message, registry)

    assert error.value.count == count
    assert error.value.limit == MAX_BARS_PER_BATCH
    assert error.value.code is StoreErrorCode.BATCH_TOO_LARGE


def test_unknown_schema_version_is_a_typed_error(registry: Registry) -> None:
    message = msgspec.structs.replace(sample_write(registry), schema_version=NEXT_VERSION)
    with pytest.raises(UnknownStoreVersionError) as error:
        encode_message(message, registry)
    assert error.value.version == NEXT_VERSION


def test_unknown_schema_version_on_decode_is_a_typed_error(registry: Registry) -> None:
    payload = FIXTURE.read_bytes().replace(
        f'"schema_version":{SCHEMA_VERSION}'.encode(), f'"schema_version":{NEXT_VERSION}'.encode(), 1
    )
    with pytest.raises(UnknownStoreVersionError) as error:
        decode_message(payload, registry)
    assert error.value.version == NEXT_VERSION


def test_unknown_type_is_a_typed_error(registry: Registry) -> None:
    payload = msgspec.json.encode({"type": "nope", "schema_version": SCHEMA_VERSION})
    with pytest.raises(UnknownStoreMessageTypeError) as error:
        decode_message(payload, registry)
    assert error.value.message_type == "nope"


def test_invalid_bar_in_a_batch_is_a_typed_error(registry: Registry) -> None:
    broken = FIXTURE.read_bytes().replace(b'"volume":120', b'"volume":-1')
    with pytest.raises(InvalidBarError, match="negative volume"):
        decode_message(broken, registry)
