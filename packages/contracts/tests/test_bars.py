import msgspec
import pytest
from contracts.bars import SCHEMA_VERSION, BarMessage, decode_bar, encode_bar
from contracts.errors import UnknownSchemaVersionError
from contracts.subjects import bars_m1_subject


def sample_bar() -> BarMessage:
    return BarMessage(
        schema_version=SCHEMA_VERSION,
        symbol="MNQ",
        ts=1735689600000000000,
        open=2050025,
        high=2050050,
        low=2050000,
        close=2050025,
        volume=120,
    )


def test_encode_decode_round_trip() -> None:
    bar = sample_bar()
    payload = encode_bar(bar)
    assert isinstance(payload, bytes)
    assert decode_bar(payload) == bar


def test_unknown_schema_version_is_a_typed_error() -> None:
    data = msgspec.to_builtins(sample_bar())
    data["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(UnknownSchemaVersionError) as error:
        decode_bar(msgspec.json.encode(data))
    assert error.value.version == SCHEMA_VERSION + 1


def test_bars_m1_subject() -> None:
    assert bars_m1_subject("MNQ") == "bars.m1.MNQ"
