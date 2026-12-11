from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from domain.bar_quality import (
    FLAG_CALENDAR_MISMATCH,
    FLAG_OUTLIER,
    FLAG_STALE,
    FLAG_SUSPECT,
    FLAG_VOLUME_SPIKE,
    FLAG_ZERO_VOLUME,
    QualityContext,
    flag_batch,
    segment_key,
    stale_run_continues,
)
from domain.calendar import HolidayKind, HolidayRow, HolidayTable
from domain.registry import CheckThresholds

CHECKS = CheckThresholds(10, 60, 10, 20, 5, Decimal("0.05"))
SATURDAY = 5
OUTLIER_MULTIPLE = 10
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
STEP = 60_000_000_000
PRICE = 1_000_000
PRIOR_COUNT = 60
PRIOR_HOLIDAYS = 20
BATCH_DAYS = 21
STALE_PRIOR = 4
NEW_YORK = ZoneInfo("America/New_York")
GROUP = "equity_index"
SOURCE = "https://www.cmegroup.com/tools-information/holiday-calendar.html"


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


def utc_ns(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return to_ns(datetime(year, month, day, hour, minute, tzinfo=UTC))


def series(
    make_bar: Callable[..., object],
    start_ts: int,
    count: int,
    **overrides: object,
) -> tuple[object, ...]:
    return tuple(make_bar(start_ts + index * STEP, **overrides) for index in range(count))


def prior_business_days(current: date, count: int) -> tuple[date, ...]:
    days: list[date] = []
    candidate = current - timedelta(days=1)
    while len(days) < count:
        if candidate.weekday() < SATURDAY:
            days.append(candidate)
        candidate -= timedelta(days=1)
    return tuple(reversed(days))


def business_days_from(start: date, count: int) -> tuple[date, ...]:
    days: list[date] = []
    candidate = start
    while len(days) < count:
        if candidate.weekday() < SATURDAY:
            days.append(candidate)
        candidate += timedelta(days=1)
    return tuple(days)


def test_zero_volume_flag(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    bar = make_bar(utc_ns(2026, 1, 5, 15), volume=0)

    result = flag_batch((bar,), make_context(), CHECKS)[0]

    assert FLAG_ZERO_VOLUME in result.flags


def test_suspect_flag(make_bar: Callable[..., object], make_context: Callable[..., QualityContext]) -> None:
    bar = make_bar(utc_ns(2026, 1, 5, 15), volume=0, high=PRICE + 10)

    result = flag_batch((bar,), make_context(), CHECKS)[0]

    assert FLAG_SUSPECT in result.flags
    assert FLAG_ZERO_VOLUME in result.flags


def test_outlier_flag_uses_the_median_of_the_last_sixty_bars(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    prior = series(make_bar, utc_ns(2026, 1, 5, 15), PRIOR_COUNT, high=PRICE + 50)
    current = make_bar(utc_ns(2026, 1, 5, 16), high=PRICE + 1_000)

    result = flag_batch((current,), make_context(prior), CHECKS)[0]

    assert FLAG_OUTLIER in result.flags


def test_early_close_day_is_one_segment_and_evaluates_outliers(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    day = date(2026, 11, 27)
    row = HolidayRow(day, HolidayKind.EARLY_CLOSE, SOURCE)
    table = HolidayTable(GROUP, frozenset({2026}), {day: row})
    start = utc_ns(2026, 11, 27, 15)
    prior = series(make_bar, start, PRIOR_COUNT, high=PRICE + 50)
    current = make_bar(start + PRIOR_COUNT * STEP, high=PRICE + 5_000)
    context = make_context(prior, table=table)

    result = flag_batch((current,), context, CHECKS)[0]

    assert segment_key(prior[0].ts, context) == segment_key(current.ts, context)
    assert FLAG_OUTLIER in result.flags


def test_missing_minutes_inside_a_session_do_not_split_a_segment(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    start = utc_ns(2026, 1, 5, 15)
    prior = (
        make_bar(start, high=PRICE + 50),
        make_bar(start + 2 * STEP, high=PRICE + 50),
    )
    current = make_bar(start + 3 * STEP, high=PRICE + 1_000)
    context = make_context(prior)

    result = flag_batch((current,), context, CHECKS)[0]

    assert segment_key(prior[-1].ts, context) == segment_key(current.ts, context)
    assert FLAG_OUTLIER in result.flags


def test_first_bar_after_a_weekend_is_not_an_outlier(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    prior = series(make_bar, utc_ns(2026, 1, 2, 21), PRIOR_COUNT, high=PRICE + 50)
    sunday_open = to_ns(datetime(2026, 1, 4, 18, tzinfo=NEW_YORK).astimezone(UTC))
    current = make_bar(sunday_open, high=PRICE + 5_000)
    context = make_context(prior)

    result = flag_batch((current,), context, CHECKS)[0]

    assert segment_key(prior[-1].ts, context) != segment_key(current.ts, context)
    assert FLAG_OUTLIER not in result.flags
    assert result.calendar_mismatch is None


def test_first_bar_after_a_holiday_is_not_an_outlier(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    prior = series(make_bar, utc_ns(2026, 11, 25, 15), PRIOR_COUNT, high=PRICE + 50)
    closed = make_bar(utc_ns(2026, 11, 26, 15))
    current = make_bar(utc_ns(2026, 11, 27, 15), high=PRICE + 5_000)
    context = make_context((*prior, closed))

    result = flag_batch((current,), context, CHECKS)[0]

    assert segment_key(closed.ts, context) != segment_key(prior[-1].ts, context)
    assert FLAG_OUTLIER not in result.flags


def test_volume_spike_flag_uses_the_same_minute_of_prior_days(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    current_day = date(2026, 2, 2)
    prior = tuple(
        make_bar(utc_ns(day.year, day.month, day.day, 15))
        for day in prior_business_days(current_day, PRIOR_HOLIDAYS)
    )
    current = make_bar(utc_ns(2026, 2, 2, 15), volume=5_000)

    result = flag_batch((current,), make_context(prior), CHECKS)[0]

    assert FLAG_VOLUME_SPIKE in result.flags


def test_volume_spike_includes_earlier_bars_of_the_batch(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    days = business_days_from(date(2026, 3, 2), BATCH_DAYS)
    bars = tuple(
        make_bar(
            utc_ns(day.year, day.month, day.day, 15),
            volume=100 if index < BATCH_DAYS - 1 else 5_000,
        )
        for index, day in enumerate(days)
    )

    result = flag_batch(bars, make_context(), CHECKS)[-1]

    assert FLAG_VOLUME_SPIKE in result.flags


def test_stale_run_started_in_context_continues_into_the_batch(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    start = utc_ns(2026, 1, 5, 15)
    prior = series(make_bar, start, STALE_PRIOR)
    current = make_bar(start + STALE_PRIOR * STEP)

    result = flag_batch((current,), make_context(prior), CHECKS)[0]

    assert FLAG_STALE in result.flags


def test_stale_run_continuity_is_exported(make_bar: Callable[..., object]) -> None:
    start = utc_ns(2026, 1, 5, 15)
    earlier = make_bar(start, volume=250)
    later = make_bar(start + STEP, volume=250)
    different = make_bar(start + STEP, volume=251)

    assert stale_run_continues(earlier, later)
    assert not stale_run_continues(earlier, different)


def test_calendar_mismatch_names_the_calendar_row(
    make_bar: Callable[..., object], make_context: Callable[..., QualityContext]
) -> None:
    bar = make_bar(utc_ns(2026, 11, 26, 15))

    result = flag_batch((bar,), make_context(), CHECKS)[0]

    assert FLAG_CALENDAR_MISMATCH in result.flags
    assert result.calendar_mismatch is not None
    assert result.calendar_mismatch.row_key == "2026-11-26"
    assert result.calendar_mismatch.kind == "holiday_closed"
    assert result.calendar_mismatch.source == SOURCE
    assert result.calendar_mismatch.group == GROUP


def test_all_thresholds_come_from_the_registry() -> None:
    assert isinstance(CHECKS, CheckThresholds)
    assert CHECKS.outlier_multiple == OUTLIER_MULTIPLE
