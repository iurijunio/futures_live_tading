from dataclasses import dataclass

from contracts.bars import BarMessage
from contracts.bridge import BridgeErrorCode, FeedStatus


@dataclass(frozen=True, slots=True)
class BarEvent:
    bar: BarMessage
    close_delay_ms: int


@dataclass(frozen=True, slots=True)
class LateTickEvent:
    symbol: str
    expiry: str
    bar_ts: int


@dataclass(frozen=True, slots=True)
class GapEvent:
    symbol: str
    expiry: str
    start: int
    end: int
    detail: str


@dataclass(frozen=True, slots=True)
class FeedStatusEvent:
    status: FeedStatus


@dataclass(frozen=True, slots=True)
class BridgeErrorEvent:
    code: BridgeErrorCode
    detail: str
    request_id: int | None = None


BridgeEvent = BarEvent | LateTickEvent | GapEvent | FeedStatusEvent | BridgeErrorEvent
