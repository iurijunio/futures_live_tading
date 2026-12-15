from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

from backfill_support import TEST_SYMBOL, session_bounds, status_day, windows_for
from contracts.reference import ReferenceData
from daily_support import BusOptions, DailyBus, StepClock
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import expected_minutes
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.schedule import AlertReporter, DailyRuns, FetchObserver, RunDue
from history_backfill.store import AlertPublisher, StoreClient

DAY = date(2026, 4, 1)
NOW = to_ns(datetime(2026, 4, 1, 22, 30, tzinfo=UTC))


class AnswerFetcher:
    """Answers every request with complete, connected, bar-less history: a settled empty day."""

    def __init__(self, now: int) -> None:
        self.now = now
        self.requested: list[int] = []

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.requested.append(start)
        return FetchResult((), FetchOutcome(True, True, True, 1, self.now))


def _previous_sessions(reference: ReferenceData, count: int) -> list[date]:
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    schedule = reference.calendar_groups[group]
    days: list[date] = []
    day = DAY - timedelta(days=1)
    while len(days) < count:
        if expected_minutes(day, schedule):
            days.append(day)
        day -= timedelta(days=1)
    return days


def _contract(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return next(
        item for item in generate_contracts(instrument, calendar, 2026, 2026) if item.expiry == "2026-04"
    )


def _run(reference: ReferenceData, options: BusOptions) -> tuple[DailyBus, AnswerFetcher]:
    bus = DailyBus(reference.registry, options)
    clock = StepClock(NOW)
    fetcher = AnswerFetcher(NOW)
    observer = FetchObserver(fetcher, RetryConfig().tries)
    reporter = AlertReporter(AlertPublisher(bus), clock)
    backfill = DayBackfill(
        observer, StoreClient(bus, reference.registry), reporter.alerts, windows_for(reference), clock
    )
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    due = RunDue(NOW, DAY, group, (_contract(reference),))
    asyncio.run(DailyRuns(backfill, reporter, observer).execute(due))
    return bus, fetcher


def test_a_closed_day_with_bars_that_is_not_final_is_refetched_by_the_daily_run(
    reference: ReferenceData,
) -> None:
    previous = _previous_sessions(reference, 1)[0]
    options = BusOptions(status_days={(TEST_SYMBOL, "2026-04"): (status_day(previous, DayStatus.PARTIAL),)})

    bus, fetcher = _run(reference, options)

    assert any(
        session_bounds(reference, previous)[0] <= start < session_bounds(reference, previous)[1]
        for start in fetcher.requested
    )
    assert previous.isoformat() in [item.trade_date for item in bus.finals]


def test_two_failed_sessions_in_a_row_are_both_retried_by_the_next_daily_update(
    reference: ReferenceData,
) -> None:
    first, second = _previous_sessions(reference, 2)
    options = BusOptions(
        status_days={
            (TEST_SYMBOL, "2026-04"): (
                status_day(second, DayStatus.NO_DATA),
                status_day(first, DayStatus.NO_DATA),
            )
        }
    )

    bus, _fetcher = _run(reference, options)

    marked = {item.trade_date for item in bus.finals}
    assert {first.isoformat(), second.isoformat()} <= marked


def test_a_final_day_is_not_refetched_by_the_daily_update(reference: ReferenceData) -> None:
    previous = _previous_sessions(reference, 1)[0]
    options = BusOptions(
        status_days={(TEST_SYMBOL, "2026-04"): (status_day(previous, DayStatus.FINAL, final=True),)}
    )

    bus, fetcher = _run(reference, options)

    assert not any(
        session_bounds(reference, previous)[0] <= start < session_bounds(reference, previous)[1]
        for start in fetcher.requested
    )
    assert previous.isoformat() not in [item.trade_date for item in bus.finals]
