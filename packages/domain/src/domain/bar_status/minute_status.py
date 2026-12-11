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
    NOT_LISTED = "not_listed"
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
    remaining = normalize_ranges(request.scope)
    found: list[StatusRange] = []

    bars = intersect_ranges(remaining, normalize_ranges(request.stored))
    _add(found, MinuteStatus.BAR, bars)
    remaining = subtract_ranges(remaining, bars)

    not_listed, remaining = split_ranges(remaining, request.contract.first_minute)
    _add(found, MinuteStatus.NOT_LISTED, not_listed)
    remaining, expired = split_ranges(remaining, request.contract.last_minute + MINUTE)
    _add(found, MinuteStatus.EXPIRED, expired)

    kind = request.holidays.day_kind(request.day)
    if kind is CalendarStatus.UNKNOWN:
        _add(found, MinuteStatus.UNKNOWN_CALENDAR, remaining)
        return tuple(found)
    if unverified_last_day(request.contract, request.schedule, request.day):
        _add(found, MinuteStatus.UNVERIFIED_CALENDAR, remaining)
        return tuple(found)

    session = () if kind is CalendarStatus.HOLIDAY_CLOSED else expected_minutes(request.day, request.schedule)
    outside = subtract_ranges(remaining, session)
    _add(found, MinuteStatus.OUTSIDE_SESSION, outside)
    remaining = intersect_ranges(remaining, session)

    if request.irregular_reason is not None:
        _add(found, MinuteStatus.IRREGULAR_DAY, remaining)
        return tuple(found)

    ended, progress = split_ranges(remaining, minute_boundary(request.as_of))
    _add(found, MinuteStatus.IN_PROGRESS, progress)
    reported = intersect_ranges(ended, _usable_coverage(request.coverage))
    _add(found, MinuteStatus.NO_BAR_REPORTED, reported)
    _add(found, MinuteStatus.MISSING, subtract_ranges(ended, reported))
    return tuple(found)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


def minute_boundary(value: datetime) -> datetime:
    return as_utc(value).replace(second=0, microsecond=0)


def normalize_ranges(ranges: Iterable[MinuteRange]) -> tuple[MinuteRange, ...]:
    """Merge overlapping and adjacent half-open minute ranges."""
    ordered = sorted(ranges, key=lambda item: (item.start, item.end))
    merged: list[MinuteRange] = []
    for item in ordered:
        if not merged or item.start > merged[-1].end:
            merged.append(item)
        elif item.end > merged[-1].end:
            merged[-1] = MinuteRange(merged[-1].start, item.end)
    return tuple(merged)


def intersect_ranges(
    left: Sequence[MinuteRange],
    right: Sequence[MinuteRange],
) -> tuple[MinuteRange, ...]:
    first = tuple(normalize_ranges(left))
    second = tuple(normalize_ranges(right))
    return normalize_ranges(
        overlap
        for left_range in first
        for right_range in second
        if (overlap := _overlap(left_range, right_range)) is not None
    )


def subtract_ranges(
    base: Sequence[MinuteRange],
    holes: Sequence[MinuteRange],
) -> tuple[MinuteRange, ...]:
    remaining = list(normalize_ranges(base))
    for hole in normalize_ranges(holes):
        kept: list[MinuteRange] = []
        for item in remaining:
            overlap = _overlap(item, hole)
            if overlap is None:
                kept.append(item)
                continue
            if overlap.start > item.start:
                kept.append(MinuteRange(item.start, overlap.start))
            if overlap.end < item.end:
                kept.append(MinuteRange(overlap.end, item.end))
        remaining = kept
    return tuple(remaining)


def split_ranges(
    ranges: Sequence[MinuteRange],
    boundary: datetime,
) -> tuple[tuple[MinuteRange, ...], tuple[MinuteRange, ...]]:
    before: list[MinuteRange] = []
    after: list[MinuteRange] = []
    for item in normalize_ranges(ranges):
        if item.start < boundary:
            before.append(MinuteRange(item.start, min(item.end, boundary)))
        if item.end > boundary:
            after.append(MinuteRange(max(item.start, boundary), item.end))
    return normalize_ranges(before), normalize_ranges(after)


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
