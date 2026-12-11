from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pytest
from domain.batch_checks import Batch, FetchRecord
from domain.calendar import WeeklySchedule
from domain.expiry import Contract
from domain.registry import CheckThresholds, Instrument, Registry

NS_PER_MICROSECOND = 1_000
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
START = datetime(2027, 1, 4, 12, tzinfo=UTC)
END = START + timedelta(days=90)
CHECKS = CheckThresholds(10, 60, 10, 20, 5, Decimal("0.05"))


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


@dataclass(frozen=True, slots=True)
class TestFetch:
    fetched_at: datetime


BarFactory = Callable[..., TestBar]
SeriesFactory = Callable[[int, int], tuple[TestBar, ...]]


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


@pytest.fixture
def schedule() -> WeeklySchedule:
    return WeeklySchedule(
        timezone="UTC",
        open_weekdays=(0, 1, 2, 3, 4, 5, 6),
        close_weekdays=(0, 1, 2, 3, 4, 5, 6),
        open_time=time(0, 0),
        close_time=time(23, 59),
        break_start=time(1, 0),
        break_end=time(2, 0),
        market_wide_gap_minutes=15,
    )


@pytest.fixture
def contract() -> Contract:
    return Contract("TEST", "2027-03", START, END, True)


@pytest.fixture
def registry() -> Registry:
    instrument = Instrument(
        symbol="TEST",
        tick_size=Decimal("0.25"),
        point_value=Decimal("2"),
        calendar_group="equity_index",
        listed_months=(3,),
        expiry_rule="third_friday",
        expiry_time=time(9, 30),
        expiry_time_checked=True,
        checks=CHECKS,
    )
    return Registry({"TEST": instrument})


@pytest.fixture
def fetch_record() -> FetchRecord:
    return TestFetch(END + timedelta(days=1))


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
        bar = TestBar("TEST", "2027-03", ts, price, price + 100, price - 100, price, volume, source)
        return replace(bar, **overrides)

    return factory


@pytest.fixture
def make_series(make_bar: BarFactory) -> SeriesFactory:
    def factory(count: int, start_ts: int) -> tuple[TestBar, ...]:
        step = 60_000_000_000
        return tuple(make_bar(start_ts + index * step) for index in range(count))

    return factory


@pytest.fixture
def batch(contract: Contract, make_bar: BarFactory, fetch_record: FetchRecord) -> Batch:
    ts = to_ns(START + timedelta(days=1))
    return Batch(contract, (make_bar(ts),), fetch_record)
