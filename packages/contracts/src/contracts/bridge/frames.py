from domain.registry import Registry

from contracts.bridge.errors import FrameTooLargeError
from contracts.bridge.messages import BridgeMessage, decode_message, encode_message

HEADER_BYTES = 4
MAX_FRAME_BYTES = 1024 * 1024


def encode_frame(message: BridgeMessage, registry: Registry) -> bytes:
    payload = encode_message(message, registry)
    if len(payload) > MAX_FRAME_BYTES:
        raise FrameTooLargeError(len(payload), MAX_FRAME_BYTES)
    return len(payload).to_bytes(HEADER_BYTES, "big") + payload


def decode_frame(data: bytes, registry: Registry) -> BridgeMessage:
    if len(data) > MAX_FRAME_BYTES:
        raise FrameTooLargeError(len(data), MAX_FRAME_BYTES)
    return decode_message(data, registry)


class FrameDecoder:
    """Splits a byte stream into messages; keeps an incomplete frame pending."""

    def __init__(self, registry: Registry) -> None:
        self._registry = registry
        self._buffer = bytearray()

    @property
    def pending(self) -> int:
        return len(self._buffer)

    def feed(self, chunk: bytes) -> list[BridgeMessage]:
        self._buffer.extend(chunk)
        messages: list[BridgeMessage] = []
        while len(self._buffer) >= HEADER_BYTES:
            size = int.from_bytes(self._buffer[:HEADER_BYTES], "big")
            if size > MAX_FRAME_BYTES:
                raise FrameTooLargeError(size, MAX_FRAME_BYTES)
            end = HEADER_BYTES + size
            if len(self._buffer) < end:
                break
            messages.append(decode_frame(bytes(self._buffer[HEADER_BYTES:end]), self._registry))
            del self._buffer[:end]
        return messages
