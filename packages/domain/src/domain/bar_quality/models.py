from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from domain.bars import NS_PER_MINUTE
from domain.calendar import HolidayTable, WeeklySchedule

NS_PER_MICROSECOND = 1_000
MINUTES_PER_DAY = 1_440
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

__all__ = [
    "EPOCH",
    "MINUTES_PER_DAY",
    "NS_PER_MICROSECOND",
    "NS_PER_MINUTE",
    "CalendarMismatch",
    "FlagResult",
    "QualityBar",
    "QualityContext",
]


class QualityBar(Protocol):
    """The OHLCV fields the flag rules need; the wire struct satisfies this protocol."""

    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int


@dataclass(frozen=True, slots=True)
class QualityContext:
    prior_bars: Sequence[QualityBar]
    schedule: WeeklySchedule
    holidays: HolidayTable


@dataclass(frozen=True, slots=True)
class CalendarMismatch:
    row_key: str
    kind: str
    source: str
    group: str

    def __str__(self) -> str:
        return f"{self.group}/{self.row_key} ({self.kind}, {self.source})"


@dataclass(frozen=True, slots=True)
class FlagResult:
    ts: int
    flags: tuple[str, ...]
    calendar_mismatch: CalendarMismatch | None = None
