from __future__ import annotations

import asyncio
from datetime import date, timedelta

from backfill_support import TEST_SYMBOL, session_bounds
from contracts.reference import ReferenceData
from daily_support import DailyBus, FakeBridgeClient, SleepRecorder, StepClock
from domain.bars import to_ns
from domain.calendar import session_close
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.schedule import AlertReporter, DailyRuns, FetchObserver, RunDue, RunKind
from history_backfill.store import AlertPublisher, StoreClient

DAY = date(2026, 4, 1)


def contract_for(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    contracts = generate_contracts(instrument, calendar, 2026, 2026)
    return next(item for item in contracts if item.expiry == "2026-04")


def test_a_day_before_its_close_is_written_but_never_marked_final(
    reference: ReferenceData,
) -> None:
    bus = DailyBus(reference.registry)
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    close = session_close(DAY, reference.calendar_groups[group], reference.holidays[group])
    assert close is not None
    clock = StepClock(to_ns(close) - 1)
    sleep = SleepRecorder(clock)
    client = FakeBridgeClient()
    observer = FetchObserver(DayFetcher(client, clock, sleep, RetryConfig()), 3)
    reporter = AlertReporter(AlertPublisher(bus), clock)
    backfill = DayBackfill(observer, StoreClient(bus, reference.registry), reporter.alerts, reference, clock)
    runs = DailyRuns(backfill, reporter, observer)
    end = session_bounds(reference, DAY)[1]
    due = RunDue(
        to_ns(close + timedelta(minutes=30)),
        RunKind.AFTER_CLOSE,
        DAY,
        group,
        (contract_for(reference),),
    )

    assert asyncio.run(runs.execute(due))
    assert clock.now < to_ns(close)
    assert to_ns(close) == end
    assert len(bus.writes) == 1
    assert bus.writes[0].fetch_record.fetched_at < to_ns(close)
    assert bus.finals == []
    assert bus.published == []
