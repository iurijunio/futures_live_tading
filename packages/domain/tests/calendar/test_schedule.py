from dataclasses import replace
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from domain.calendar import (
    CalendarStatus,
    HolidayKind,
    HolidayRow,
    HolidayTable,
    WeeklySchedule,
    expected_minutes,
    session_close,
    trading_day,
)

NEW_YORK = ZoneInfo("America/New_York")
EXPECTED_MINUTES = 1380
BREAK_MINUTES = 60
BROKEN_RANGE_COUNT = 2


@pytest.fixture
def schedule() -> WeeklySchedule:
    return WeeklySchedule(
        timezone="America/New_York",
        open_weekdays=(6, 0, 1, 2, 3),
        close_weekdays=(0, 1, 2, 3, 4),
        open_time=time(18, 0),
        close_time=time(17, 0),
        break_start=time(17, 0),
        break_end=time(18, 0),
        market_wide_gap_minutes=15,
    )


def utc_at(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=NEW_YORK).astimezone(UTC)


@pytest.mark.parametrize(
    ("sunday", "open_utc_hour", "trade_date"),
    [
        (date(2026, 3, 8), 22, date(2026, 3, 9)),
        (date(2026, 11, 1), 23, date(2026, 11, 2)),
        (date(2027, 3, 14), 22, date(2027, 3, 15)),
        (date(2027, 11, 7), 23, date(2027, 11, 8)),
    ],
)
def test_sunday_open_follows_dst(
    sunday: date,
    open_utc_hour: int,
    trade_date: date,
    schedule: WeeklySchedule,
) -> None:
    sunday_open = datetime(sunday.year, sunday.month, sunday.day, 18, tzinfo=NEW_YORK)

    assert sunday_open.astimezone(UTC) == datetime(
        sunday.year, sunday.month, sunday.day, open_utc_hour, tzinfo=UTC
    )
    assert trading_day(sunday_open.astimezone(UTC), schedule) == trade_date


@pytest.mark.parametrize(
    ("trade_date", "start", "end"),
    [
        (
            date(2026, 3, 9),
            datetime(2026, 3, 8, 22, tzinfo=UTC),
            datetime(2026, 3, 9, 21, tzinfo=UTC),
        ),
        (
            date(2026, 11, 2),
            datetime(2026, 11, 1, 23, tzinfo=UTC),
            datetime(2026, 11, 2, 22, tzinfo=UTC),
        ),
        (
            date(2027, 3, 15),
            datetime(2027, 3, 14, 22, tzinfo=UTC),
            datetime(2027, 3, 15, 21, tzinfo=UTC),
        ),
        (
            date(2027, 11, 8),
            datetime(2027, 11, 7, 23, tzinfo=UTC),
            datetime(2027, 11, 8, 22, tzinfo=UTC),
        ),
    ],
)
def test_expected_minutes_follow_dst(
    trade_date: date,
    start: datetime,
    end: datetime,
    schedule: WeeklySchedule,
) -> None:
    ranges = expected_minutes(trade_date, schedule)

    assert len(ranges) == 1
    assert ranges[0].start == start
    assert ranges[0].end == end
    assert ranges[0].minutes == EXPECTED_MINUTES
    assert ranges[0].end == utc_at(trade_date.year, trade_date.month, trade_date.day, 17)


@pytest.mark.parametrize(
    "local_time",
    [
        (2026, 1, 5, 17, 0),
        (2026, 1, 5, 17, 59),
        (2026, 1, 3, 12, 0),
        (2026, 1, 3, 19, 0),
        (2026, 1, 4, 12, 0),
        (2026, 1, 2, 18, 0),
    ],
)
def test_break_weekend_and_friday_evening_have_no_trading_day(
    local_time: tuple[int, int, int, int, int],
    schedule: WeeklySchedule,
) -> None:
    assert trading_day(utc_at(*local_time), schedule) is None


def test_regular_weekday_and_next_session_open(schedule: WeeklySchedule) -> None:
    assert trading_day(utc_at(2026, 1, 5, 16, 59), schedule) == date(2026, 1, 5)
    assert trading_day(utc_at(2026, 1, 5, 18, 0), schedule) == date(2026, 1, 6)
    assert trading_day(utc_at(2026, 1, 9, 16, 59), schedule) == date(2026, 1, 9)
    assert expected_minutes(date(2026, 1, 3), schedule) == ()


@pytest.mark.parametrize(
    ("local_time", "expected"),
    [
        ((2025, 1, 6, 16, 59), date(2025, 1, 6)),
        ((2025, 1, 6, 18, 0), date(2025, 1, 7)),
        ((2025, 3, 9, 18, 0), date(2025, 3, 10)),
        ((2025, 7, 14, 18, 0), date(2025, 7, 15)),
        ((2025, 11, 2, 18, 0), date(2025, 11, 3)),
        ((2025, 1, 6, 17, 30), None),
        ((2025, 1, 4, 19, 0), None),
    ],
)
def test_sessions_from_the_fixed_hours_move_to_the_schedule(
    local_time: tuple[int, int, int, int, int],
    expected: date | None,
    schedule: WeeklySchedule,
) -> None:
    assert trading_day(utc_at(*local_time), schedule) == expected


def test_expected_minutes_subtracts_an_in_session_break(schedule: WeeklySchedule) -> None:
    with_break = replace(schedule, break_start=time(12, 0), break_end=time(13, 0))

    ranges = expected_minutes(date(2026, 1, 5), with_break)

    assert len(ranges) == BROKEN_RANGE_COUNT
    assert ranges[0].end == utc_at(2026, 1, 5, 12, 0)
    assert ranges[1].start == utc_at(2026, 1, 5, 13, 0)
    assert sum(item.minutes for item in ranges) == EXPECTED_MINUTES - BREAK_MINUTES


def test_naive_timestamp_is_rejected(schedule: WeeklySchedule) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        trading_day(datetime(2026, 1, 5, 15, 0), schedule)


def holiday_table(day: date, kind: HolidayKind) -> HolidayTable:
    return HolidayTable(
        group="equity_index",
        complete_years=frozenset({day.year}),
        rows={day: HolidayRow(day, kind, "test")},
    )


@pytest.fixture
def ordinary_holidays() -> HolidayTable:
    return HolidayTable(group="equity_index", complete_years=frozenset({2026}), rows={})


def test_session_close_on_a_normal_day(
    schedule: WeeklySchedule,
    ordinary_holidays: HolidayTable,
) -> None:
    assert session_close(date(2026, 1, 5), schedule, ordinary_holidays) == utc_at(2026, 1, 5, 17)


def test_session_close_on_a_holiday_closed_row(schedule: WeeklySchedule) -> None:
    day = date(2025, 12, 25)
    table = holiday_table(day, HolidayKind.HOLIDAY_CLOSED)

    assert table.day_kind(day) is CalendarStatus.HOLIDAY_CLOSED
    assert session_close(day, schedule, table) is None


def test_session_close_on_an_early_close_row(schedule: WeeklySchedule) -> None:
    day = date(2025, 11, 28)
    table = holiday_table(day, HolidayKind.EARLY_CLOSE)

    assert table.day_kind(day) is CalendarStatus.EARLY_CLOSE
    assert session_close(day, schedule, table) == utc_at(2025, 11, 28, 17)


def test_session_close_without_a_session(
    schedule: WeeklySchedule,
    ordinary_holidays: HolidayTable,
) -> None:
    assert session_close(date(2026, 1, 3), schedule, ordinary_holidays) is None


@pytest.mark.parametrize(
    ("trade_date", "close_utc"),
    [
        (date(2026, 3, 9), datetime(2026, 3, 9, 21, tzinfo=UTC)),
        (date(2026, 11, 2), datetime(2026, 11, 2, 22, tzinfo=UTC)),
    ],
)
def test_session_close_follows_dst(
    trade_date: date,
    close_utc: datetime,
    schedule: WeeklySchedule,
    ordinary_holidays: HolidayTable,
) -> None:
    assert session_close(trade_date, schedule, ordinary_holidays) == close_utc
