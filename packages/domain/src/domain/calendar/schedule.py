from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo

from domain.calendar.holidays import CalendarStatus, HolidayTable


@cache
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


@dataclass(frozen=True, slots=True)
class WeeklySchedule:
    timezone: str
    open_weekdays: tuple[int, ...]
    close_weekdays: tuple[int, ...]
    open_time: time
    close_time: time
    break_start: time
    break_end: time
    market_wide_gap_minutes: int

    @property
    def zone(self) -> ZoneInfo:
        return _zone(self.timezone)


@dataclass(frozen=True, slots=True)
class MinuteRange:
    start: datetime
    end: datetime

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def trading_day(ts: datetime, schedule: WeeklySchedule) -> date | None:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    local = ts.astimezone(schedule.zone)
    clock = local.time()
    if schedule.break_start <= clock < schedule.break_end:
        return None
    if local.weekday() in schedule.close_weekdays and clock < schedule.close_time:
        return local.date()
    if local.weekday() in schedule.open_weekdays and clock >= schedule.open_time:
        return local.date() + timedelta(days=1)
    return None


@cache
def expected_minutes(trade_date: date, schedule: WeeklySchedule) -> tuple[MinuteRange, ...]:
    """Normal-session minutes in UTC; callers combine this with HolidayTable.day_kind for exceptions."""
    if trade_date.weekday() not in schedule.close_weekdays:
        return ()
    open_date = _previous_open_date(trade_date, schedule)
    if open_date is None:
        return ()
    start = _local_datetime(open_date, schedule.open_time, schedule)
    end = _local_datetime(trade_date, schedule.close_time, schedule)
    if end <= start:
        return ()
    session = MinuteRange(start.astimezone(UTC), end.astimezone(UTC))
    breaks = _break_ranges(open_date, trade_date, session, schedule)
    return _subtract(session, breaks)


def session_close(
    trade_date: date,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
) -> datetime | None:
    """UTC end of the last expected minute, or none when the day has no session.

    An early-close row carries no hour, so the weekly close is a late bound; a fetch after it is
    also after the real early close, which is what the final-mark rule needs.
    """
    if holidays.day_kind(trade_date) is CalendarStatus.HOLIDAY_CLOSED:
        return None
    ranges = expected_minutes(trade_date, schedule)
    return ranges[-1].end if ranges else None


def _previous_open_date(trade_date: date, schedule: WeeklySchedule) -> date | None:
    for days_back in range(1, 8):
        candidate = trade_date - timedelta(days=days_back)
        if candidate.weekday() in schedule.open_weekdays:
            return candidate
    return None


def _local_datetime(day: date, clock: time, schedule: WeeklySchedule) -> datetime:
    return datetime.combine(day, clock, tzinfo=schedule.zone)


def _break_ranges(
    open_date: date,
    trade_date: date,
    session: MinuteRange,
    schedule: WeeklySchedule,
) -> tuple[MinuteRange, ...]:
    ranges: list[MinuteRange] = []
    day = open_date
    while day <= trade_date:
        start = _local_datetime(day, schedule.break_start, schedule)
        end = _local_datetime(day, schedule.break_end, schedule)
        if schedule.break_end <= schedule.break_start:
            end += timedelta(days=1)
        candidate = MinuteRange(start.astimezone(UTC), end.astimezone(UTC))
        overlap = _intersect(candidate, session)
        if overlap is not None:
            ranges.append(overlap)
        day += timedelta(days=1)
    return tuple(ranges)


def _intersect(left: MinuteRange, right: MinuteRange) -> MinuteRange | None:
    start = max(left.start, right.start)
    end = min(left.end, right.end)
    return MinuteRange(start, end) if start < end else None


def _subtract(session: MinuteRange, breaks: tuple[MinuteRange, ...]) -> tuple[MinuteRange, ...]:
    parts = [session]
    for hole in breaks:
        remaining: list[MinuteRange] = []
        for part in parts:
            if hole.end <= part.start or hole.start >= part.end:
                remaining.append(part)
                continue
            if hole.start > part.start:
                remaining.append(MinuteRange(part.start, hole.start))
            if hole.end < part.end:
                remaining.append(MinuteRange(hole.end, part.end))
        parts = remaining
    return tuple(parts)
