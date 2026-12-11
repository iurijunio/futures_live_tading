from datetime import date, datetime, time, timedelta

from domain.bar_quality.models import (
    EPOCH,
    MINUTES_PER_DAY,
    NS_PER_MICROSECOND,
    NS_PER_MINUTE,
    CalendarMismatch,
    QualityContext,
)
from domain.calendar import HolidayKind, WeeklySchedule, trading_day

WEEKLY_SOURCE = "weekly_schedule"


def bar_datetime(ts: int) -> datetime:
    return EPOCH + timedelta(microseconds=ts // NS_PER_MICROSECOND)


def minute_of_day(ts: int) -> int:
    return (ts // NS_PER_MINUTE) % MINUTES_PER_DAY


def trade_day(ts: int, context: QualityContext) -> date | None:
    return trading_day(bar_datetime(ts), context.schedule)


def segment_key(ts: int, context: QualityContext) -> tuple[object, ...]:
    day = trade_day(ts, context)
    if day is None:
        return ("outside", ts)
    if not context.holidays.is_complete(day.year):
        return ("normal", day)
    row = context.holidays.row_for(day)
    if row is not None and row.kind is HolidayKind.HOLIDAY_CLOSED:
        return ("closed", day, ts)
    return ("normal", day)


def calendar_mismatch_for(ts: int, context: QualityContext) -> CalendarMismatch | None:
    day = trade_day(ts, context)
    if day is None:
        kind = _outside_kind(bar_datetime(ts).astimezone(context.schedule.zone), context.schedule)
        return CalendarMismatch(kind, kind, WEEKLY_SOURCE, context.holidays.group)
    if not context.holidays.is_complete(day.year):
        return None
    row = context.holidays.row_for(day)
    if row is None or row.kind is not HolidayKind.HOLIDAY_CLOSED:
        # Early closes have no hours in the table; the day is irregular, not a mismatch per minute.
        return None
    return CalendarMismatch(
        day.isoformat(),
        row.kind.value,
        row.source,
        context.holidays.group,
    )


def _outside_kind(local: datetime, schedule: WeeklySchedule) -> str:
    clock = local.time()
    if local.weekday() in schedule.close_weekdays and _in_break(clock, schedule):
        return "daily_break"
    return "weekend"


def _in_break(clock: time, schedule: WeeklySchedule) -> bool:
    start = schedule.break_start
    end = schedule.break_end
    if end <= start:
        return clock >= start or clock < end
    return start <= clock < end
