from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pytest
from domain.bar_quality import QualityContext
from domain.calendar import HolidayKind, HolidayRow, HolidayTable, WeeklySchedule
from domain.registry import CheckThresholds

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
CHECKS = CheckThresholds(10, 60, 10, 20, 5, Decimal("0.05"))
HOLIDAY = datetime(2026, 11, 26, 15, tzinfo=UTC)
SOURCE = "https://www.cmegroup.com/tools-information/holiday-calendar.html"


@dataclass(frozen=True, slots=True)
class TestBar:
    symbol: str
    expiry: str
    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int
    source: str


BarFactory = Callable[..., TestBar]
ContextFactory = Callable[..., QualityContext]


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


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


@pytest.fixture
def holidays() -> HolidayTable:
    return HolidayTable(
        group="equity_index",
        complete_years=frozenset({2026, 2027}),
        rows={HOLIDAY.date(): HolidayRow(HOLIDAY.date(), HolidayKind.HOLIDAY_CLOSED, SOURCE)},
    )


@pytest.fixture
def make_bar() -> BarFactory:
    def factory(
        ts: int,
        *,
        price: int = 1_000_000,
        volume: int = 100,
        source: str = "history",
        **overrides: object,
    ) -> TestBar:
        bar = TestBar("TEST", "2027-03", ts, price, price, price, price, volume, source)
        return replace(bar, **overrides)

    return factory


@pytest.fixture
def make_context(schedule: WeeklySchedule, holidays: HolidayTable) -> ContextFactory:
    def factory(
        prior: tuple[TestBar, ...] = (),
        *,
        weekly: WeeklySchedule = schedule,
        table: HolidayTable = holidays,
    ) -> QualityContext:
        return QualityContext(prior, weekly, table)

    return factory
