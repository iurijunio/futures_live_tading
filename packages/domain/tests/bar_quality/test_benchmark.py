from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from time import perf_counter

import pytest
from domain.bar_quality import QualityContext, flag_batch
from domain.batch_checks import Batch, check_batch
from domain.calendar import HolidayTable, WeeklySchedule
from domain.expiry import Contract
from domain.registry import CheckThresholds, Instrument, Registry

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
STEP = 60_000_000_000
BAR_COUNT = 350_000
WINDOW = 60
LIMIT_SECONDS = 30
PRICE = 1_000_000
MINUTE = time(0, 0)


@dataclass(frozen=True, slots=True)
class BenchFetch:
    fetched_at: datetime


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


def bench_schedule() -> WeeklySchedule:
    return WeeklySchedule(
        timezone="UTC",
        open_weekdays=tuple(range(7)),
        close_weekdays=tuple(range(7)),
        open_time=MINUTE,
        close_time=time(23, 59),
        break_start=time(1, 0),
        break_end=time(2, 0),
        market_wide_gap_minutes=15,
    )


def bench_contract(start: datetime) -> Contract:
    return Contract(
        "TEST",
        "2027-03",
        start,
        start + timedelta(minutes=BAR_COUNT + 1),
        True,
    )


def bench_registry(checks: CheckThresholds) -> Registry:
    instrument = Instrument(
        "TEST",
        Decimal("0.25"),
        Decimal("2"),
        "equity_index",
        (3,),
        "third_friday",
        time(9, 30),
        True,
        checks,
    )
    return Registry({instrument.symbol: instrument})


@pytest.mark.slow
def test_rules_run_over_350_000_bars(make_bar: Callable[..., object]) -> None:
    start = datetime(2027, 1, 4, 12, tzinfo=UTC)
    bars = tuple(
        make_bar(
            to_ns(start) + index * STEP,
            price=PRICE + (index % WINDOW) * 25,
            volume=100 + index % 50,
        )
        for index in range(BAR_COUNT)
    )
    checks = CheckThresholds(10, WINDOW, 10, 20, 5, Decimal("0.05"))
    holidays = HolidayTable("equity_index", frozenset({2027}), {})
    context = QualityContext(bars[:WINDOW], bench_schedule(), holidays)
    batch = Batch(
        bench_contract(start),
        bars,
        BenchFetch(datetime(2028, 1, 1, tzinfo=UTC)),
    )

    began = perf_counter()
    results = flag_batch(bars, context, checks)
    check_batch(batch, bench_registry(checks))
    elapsed = perf_counter() - began

    print(f"{BAR_COUNT} bars: {elapsed:.3f}s")
    assert len(results) == BAR_COUNT
    assert elapsed < LIMIT_SECONDS
