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


def test_unknown_version_with_a_different_shape_is_a_typed_error() -> None:
    payload = msgspec.json.encode({"schema_version": SCHEMA_VERSION + 1, "unrelated": True})
    with pytest.raises(UnknownSchemaVersionError) as error:
        decode_bar(payload)
    assert error.value.version == SCHEMA_VERSION + 1


def test_malformed_current_version_is_a_validation_error() -> None:
    payload = msgspec.json.encode({"schema_version": SCHEMA_VERSION, "symbol": "MNQ"})
    with pytest.raises(msgspec.ValidationError):
        decode_bar(payload)


def test_encode_rejects_an_unknown_schema_version() -> None:
    bar = msgspec.structs.replace(sample_bar(), schema_version=SCHEMA_VERSION + 1)
    with pytest.raises(UnknownSchemaVersionError) as error:
        encode_bar(bar)
    assert error.value.version == SCHEMA_VERSION + 1


def test_bars_m1_subject() -> None:
    assert bars_m1_subject("MNQ") == "bars.m1.MNQ"
