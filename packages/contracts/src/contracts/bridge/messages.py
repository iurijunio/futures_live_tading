from typing import get_args

import msgspec
from domain.registry import Registry

from contracts.bars import BarMessage, validate_bar
from contracts.bridge.errors import (
    BridgeErrorCode,
    UnknownMessageTypeError,
    UnknownProtocolVersionError,
)

PROTOCOL_VERSION = 1


class MessageBase(msgspec.Struct, frozen=True, tag_field="type"):
    protocol_version: int


class Hello(MessageBase, tag="hello"):
    token: str


class HistoryRequest(MessageBase, tag="history_request"):
    request_id: int
    symbol: str
    expiry: str
    start: int
    end: int


class Subscribe(MessageBase, tag="subscribe"):
    request_id: int
    symbol: str
    expiry: str


class Unsubscribe(MessageBase, tag="unsubscribe"):
    symbol: str
    expiry: str


class Heartbeat(MessageBase, tag="heartbeat"):
    pass


class Welcome(MessageBase, tag="welcome"):
    pass


class HistoryChunk(MessageBase, tag="history_chunk"):
    request_id: int
    bars: list[BarMessage]


class HistoryEnd(MessageBase, tag="history_end"):
    request_id: int
    count: int
    first_ts: int | None
    last_ts: int | None


class Subscribed(MessageBase, tag="subscribed"):
    request_id: int
    symbol: str
    expiry: str


class Bar(MessageBase, tag="bar"):
    bar: BarMessage
    close_delay_ms: int


class LateTick(MessageBase, tag="late_tick"):
    symbol: str
    expiry: str
    bar_ts: int


class FeedStatus(MessageBase, tag="feed_status"):
    connection: str
    connected: bool
    delayed: bool
    last_tick_ts: int | None


class Error(MessageBase, tag="error"):
    request_id: int | None
    code: BridgeErrorCode
    detail: str


BridgeMessage = (
    Hello
    | HistoryRequest
    | Subscribe
    | Unsubscribe
    | Heartbeat
    | Welcome
    | HistoryChunk
    | HistoryEnd
    | Subscribed
    | Bar
    | LateTick
    | FeedStatus
    | Error
)


class BridgeHeader(msgspec.Struct, frozen=True):
    type: str
    protocol_version: int


MESSAGE_TYPES = frozenset(member.__struct_config__.tag for member in get_args(BridgeMessage))


def validate_message_bars(message: BridgeMessage, registry: Registry) -> None:
    if isinstance(message, HistoryChunk):
        for bar in message.bars:
            validate_bar(bar, registry)
    elif isinstance(message, Bar):
        validate_bar(message.bar, registry)


def encode_message(message: BridgeMessage, registry: Registry) -> bytes:
    validate_message_bars(message, registry)
    return msgspec.json.encode(message)


def decode_message(payload: bytes, registry: Registry, *, validate_bars: bool = True) -> BridgeMessage:
    header = msgspec.json.decode(payload, type=BridgeHeader)
    if header.protocol_version != PROTOCOL_VERSION:
        raise UnknownProtocolVersionError(header.protocol_version)
    if header.type not in MESSAGE_TYPES:
        raise UnknownMessageTypeError(header.type)
    message = msgspec.json.decode(payload, type=BridgeMessage)
    if validate_bars:
        validate_message_bars(message, registry)
    return message
