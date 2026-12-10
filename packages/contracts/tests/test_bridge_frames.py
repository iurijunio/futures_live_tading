from pathlib import Path

import msgspec
import pytest
from contracts.bridge import (
    HEADER_BYTES,
    MAX_FRAME_BYTES,
    PROTOCOL_VERSION,
    FrameDecoder,
    FrameTooLargeError,
    Heartbeat,
    Hello,
    UnknownMessageTypeError,
    UnknownProtocolVersionError,
    decode_frame,
    encode_frame,
)

PARTIAL_HEADER = 2
NEXT_VERSION = PROTOCOL_VERSION + 1


def test_frame_round_trip() -> None:
    frame = encode_frame(Hello(PROTOCOL_VERSION, "token"))
    assert int.from_bytes(frame[:HEADER_BYTES], "big") == len(frame) - HEADER_BYTES
    assert decode_frame(frame[HEADER_BYTES:]) == Hello(PROTOCOL_VERSION, "token")


def test_partial_header_and_body_stay_pending() -> None:
    decoder = FrameDecoder()
    frame = encode_frame(Heartbeat(PROTOCOL_VERSION))
    assert decoder.feed(frame[:PARTIAL_HEADER]) == []
    assert decoder.pending == PARTIAL_HEADER
    assert decoder.feed(frame[PARTIAL_HEADER:HEADER_BYTES]) == []
    assert decoder.feed(frame[HEADER_BYTES:-1]) == []
    assert decoder.pending == len(frame) - 1
    assert decoder.feed(frame[-1:]) == [Heartbeat(PROTOCOL_VERSION)]
    assert decoder.pending == 0


def test_joined_frames_are_split() -> None:
    decoder = FrameDecoder()
    first = encode_frame(Heartbeat(PROTOCOL_VERSION))
    second = encode_frame(Hello(PROTOCOL_VERSION, "token"))
    assert decoder.feed(first + second) == [
        Heartbeat(PROTOCOL_VERSION),
        Hello(PROTOCOL_VERSION, "token"),
    ]


def test_oversize_frame_is_a_typed_error() -> None:
    decoder = FrameDecoder()
    size = (MAX_FRAME_BYTES + 1).to_bytes(HEADER_BYTES, "big")
    with pytest.raises(FrameTooLargeError) as error:
        decoder.feed(size)
    assert error.value.size == MAX_FRAME_BYTES + 1
    with pytest.raises(FrameTooLargeError):
        decode_frame(b"x" * (MAX_FRAME_BYTES + 1))


def test_unknown_type_and_version_are_typed_errors() -> None:
    unknown_type = msgspec.json.encode({"type": "nope", "protocol_version": PROTOCOL_VERSION})
    with pytest.raises(UnknownMessageTypeError) as type_error:
        decode_frame(unknown_type)
    assert type_error.value.message_type == "nope"

    unknown_version = msgspec.json.encode({"type": "heartbeat", "protocol_version": NEXT_VERSION})
    with pytest.raises(UnknownProtocolVersionError) as version_error:
        decode_frame(unknown_version)
    assert version_error.value.version == NEXT_VERSION


def test_invalid_bar_in_a_frame_is_a_typed_error() -> None:
    fixture = Path(__file__).parents[1] / "fixtures" / "bridge" / "bar.json"
    broken = fixture.read_bytes().replace(b'"open":2050025', b'"open":2050001')
    with pytest.raises(ValueError, match="off the instrument tick grid"):
        decode_frame(broken)
