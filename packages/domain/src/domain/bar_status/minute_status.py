from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

from domain.calendar import (
    CalendarStatus,
    HolidayTable,
    MinuteRange,
    WeeklySchedule,
    expected_minutes,
    trading_day,
)
from domain.expiry import Contract

MINUTE = timedelta(minutes=1)


class MinuteStatus(StrEnum):
    BAR = "bar"
    EXPIRED = "expired"
    UNKNOWN_CALENDAR = "unknown_calendar"
    UNVERIFIED_CALENDAR = "unverified_calendar"
    OUTSIDE_SESSION = "outside_session"
    IRREGULAR_DAY = "irregular_day"
    IN_PROGRESS = "in_progress"
    NO_BAR_REPORTED = "no_bar_reported"
    MISSING = "missing"


MINUTE_STATUS_PRIORITY = tuple(MinuteStatus)


@dataclass(frozen=True, slots=True)
class FetchCoverage:
    """Minute ranges covered by fetches; incomplete or disconnected fetches do not count."""

    ranges: tuple[MinuteRange, ...] = ()
    complete: bool = True
    connected: bool = True


@dataclass(frozen=True, slots=True)
class StatusRange:
    status: MinuteStatus
    ranges: tuple[MinuteRange, ...]


@dataclass(frozen=True, slots=True)
class MinuteStatusInput:
    contract: Contract
    day: date
    schedule: WeeklySchedule
    holidays: HolidayTable
    as_of: datetime
    scope: tuple[MinuteRange, ...]
    stored: tuple[MinuteRange, ...] = ()
    coverage: FetchCoverage = field(default_factory=FetchCoverage)
    irregular_reason: str | None = None


def minute_status_ranges(request: MinuteStatusInput) -> tuple[StatusRange, ...]:
    """Classify minute ranges once, in the order of the spec's minute-status table."""
    scope = normalize_ranges(request.scope)
    remaining = scope
    found: list[StatusRange] = []
    bars = _intersect_ordered(remaining, normalize_ranges(request.stored))
    _add(found, MinuteStatus.BAR, bars)
    remaining = _subtract_ordered(remaining, bars)
    if not remaining:
        return tuple(found)
    remaining, expired = _split_ordered(remaining, request.contract.last_minute + MINUTE)
    _add(found, MinuteStatus.EXPIRED, expired)
    kind = request.holidays.day_kind(request.day)
    if kind is CalendarStatus.UNKNOWN:
        _add(found, MinuteStatus.UNKNOWN_CALENDAR, remaining)
        return tuple(found)
    if unverified_last_day(request.contract, request.schedule, request.day):
        _add(found, MinuteStatus.UNVERIFIED_CALENDAR, remaining)
        return tuple(found)

    session = (
        ()
        if kind is CalendarStatus.HOLIDAY_CLOSED
        else normalize_ranges(expected_minutes(request.day, request.schedule))
    )
    if session != scope:
        outside = _subtract_ordered(remaining, session)
        _add(found, MinuteStatus.OUTSIDE_SESSION, outside)
        remaining = _intersect_ordered(remaining, session)
    if request.irregular_reason is not None:
        _add(found, MinuteStatus.IRREGULAR_DAY, remaining)
        return tuple(found)

    ended, progress = _split_ordered(remaining, minute_boundary(request.as_of))
    _add(found, MinuteStatus.IN_PROGRESS, progress)
    reported = _intersect_ordered(ended, _usable_coverage(request.coverage))
    _add(found, MinuteStatus.NO_BAR_REPORTED, reported)
    _add(found, MinuteStatus.MISSING, _subtract_ordered(ended, reported))
    return tuple(found)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


def minute_boundary(value: datetime) -> datetime:
    return as_utc(value).replace(second=0, microsecond=0)


def normalize_ranges(ranges: Iterable[MinuteRange]) -> tuple[MinuteRange, ...]:
    """Merge overlapping and adjacent half-open minute ranges."""
    items = list(ranges)
    if len(items) <= 1:
        return tuple(items)
    items.sort(key=lambda item: (item.start, item.end))
    merged: list[MinuteRange] = []
    for item in items:
        if not merged or item.start > merged[-1].end:
            merged.append(item)
        elif item.end > merged[-1].end:
            merged[-1] = MinuteRange(merged[-1].start, item.end)
    return tuple(merged)


def intersect_ranges(
    left: Sequence[MinuteRange],
    right: Sequence[MinuteRange],
) -> tuple[MinuteRange, ...]:
    return _intersect_ordered(normalize_ranges(left), normalize_ranges(right))


def subtract_ranges(
    base: Sequence[MinuteRange],
    holes: Sequence[MinuteRange],
) -> tuple[MinuteRange, ...]:
    return _subtract_ordered(normalize_ranges(base), normalize_ranges(holes))


def split_ranges(
    ranges: Sequence[MinuteRange],
    boundary: datetime,
) -> tuple[tuple[MinuteRange, ...], tuple[MinuteRange, ...]]:
    return _split_ordered(normalize_ranges(ranges), boundary)


def _intersect_ordered(
    first: Sequence[MinuteRange], second: Sequence[MinuteRange]
) -> tuple[MinuteRange, ...]:
    if not first or not second:
        return ()
    result: list[MinuteRange] = []
    left_index = right_index = 0
    while left_index < len(first) and right_index < len(second):
        left_range, right_range = first[left_index], second[right_index]
        overlap = _overlap(left_range, right_range)
        if overlap is not None:
            result.append(overlap)
        if left_range.end < right_range.end:
            left_index += 1
        elif right_range.end < left_range.end:
            right_index += 1
        else:
            left_index += 1
            right_index += 1
    return tuple(result)


def _subtract_ordered(
    ordered: Sequence[MinuteRange], removed: Sequence[MinuteRange]
) -> tuple[MinuteRange, ...]:
    if not ordered or not removed:
        return tuple(ordered)
    result: list[MinuteRange] = []
    hole_index = 0
    for item in ordered:
        start, end = item.start, item.end
        while hole_index < len(removed) and removed[hole_index].end <= start:
            hole_index += 1
        index = hole_index
        while index < len(removed) and removed[index].start < end:
            hole = removed[index]
            if hole.start > start:
                result.append(MinuteRange(start, min(hole.start, end)))
            if hole.end >= end:
                start = end
                break
            start = hole.end
            index += 1
        if start < end:
            result.append(MinuteRange(start, end))
    return tuple(result)


def _split_ordered(
    ordered: Sequence[MinuteRange], boundary: datetime
) -> tuple[tuple[MinuteRange, ...], tuple[MinuteRange, ...]]:
    if not ordered:
        return (), ()
    if ordered[-1].end <= boundary:
        return tuple(ordered), ()
    if ordered[0].start >= boundary:
        return (), tuple(ordered)
    before: list[MinuteRange] = []
    after: list[MinuteRange] = []
    for item in ordered:
        if item.start < boundary:
            before.append(MinuteRange(item.start, min(item.end, boundary)))
        if item.end > boundary:
            after.append(MinuteRange(max(item.start, boundary), item.end))
    return tuple(before), tuple(after)


def _add(found: list[StatusRange], status: MinuteStatus, ranges: Sequence[MinuteRange]) -> None:
    if ranges:
        found.append(StatusRange(status, tuple(ranges)))


def _overlap(left: MinuteRange, right: MinuteRange) -> MinuteRange | None:
    start = max(left.start, right.start)
    end = min(left.end, right.end)
    return MinuteRange(start, end) if start < end else None


def unverified_last_day(
    contract: Contract,
    schedule: WeeklySchedule,
    day: date,
) -> bool:
    if contract.last_day_verified:
        return False
    return trading_day(contract.last_minute, schedule) == day


def _usable_coverage(coverage: FetchCoverage) -> tuple[MinuteRange, ...]:
    if not coverage.complete or not coverage.connected:
        return ()
    return normalize_ranges(coverage.ranges)
