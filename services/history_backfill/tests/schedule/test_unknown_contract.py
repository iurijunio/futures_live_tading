from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime

import pytest
from backfill_support import TEST_SYMBOL, status_day, windows_for
from contracts.alerts import AlertKind
from contracts.reference import ReferenceData
from daily_support import BusOptions, DailyBus, StepClock
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.schedule import AlertReporter, DailyRuns, FetchObserver, RunDue
from history_backfill.store import AlertPublisher, StoreClient

DAY = date(2026, 4, 1)
AFTER_EXPIRY = to_ns(datetime(2026, 4, 20, 12, tzinfo=UTC))
WHILE_TRADING = to_ns(datetime(2026, 4, 10, 12, tzinfo=UTC))


class UnknownFetcher:
    """A data source that answers every request with `unknown_contract`."""

    def __init__(self, now: int) -> None:
        self.now = now
        self.calls = 0

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls += 1
        return FetchResult((), FetchOutcome(True, True, True, 1, self.now, unknown_contract=True))


def _contract(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return next(
        item for item in generate_contracts(instrument, calendar, 2026, 2026) if item.expiry == "2026-04"
    )


def _due(reference: ReferenceData, at: int) -> RunDue:
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    return RunDue(at, DAY, group, (_contract(reference),))


def _execute(
    reference: ReferenceData,
    now: int,
    options: BusOptions | None = None,
) -> tuple[DailyBus, bool]:
    bus = DailyBus(reference.registry, options)
    clock = StepClock(now)
    observer = FetchObserver(UnknownFetcher(now), RetryConfig().tries)
    reporter = AlertReporter(AlertPublisher(bus), clock)
    backfill = DayBackfill(
        observer, StoreClient(bus, reference.registry), reporter.alerts, windows_for(reference), clock
    )
    runs = DailyRuns(backfill, reporter, observer)
    return bus, asyncio.run(runs.execute(_due(reference, now)))


def _stored_day_options() -> BusOptions:
    return BusOptions(status_days={(TEST_SYMBOL, "2026-04"): (status_day(DAY, DayStatus.FINAL),)})


def test_unknown_contract_with_stored_bars_alerts_and_keeps_the_day_open(reference: ReferenceData) -> None:
    bus, completed = _execute(reference, AFTER_EXPIRY, _stored_day_options())

    assert completed
    assert bus.finals == []
    assert bus.writes == []
    alerts = [alert for _, alert in bus.published]
    assert [alert.kind for alert in alerts] == [AlertKind.DAY_NOT_FINAL]
    assert alerts[0].contract is not None
    assert (alerts[0].contract.symbol, alerts[0].contract.expiry) == (TEST_SYMBOL, "2026-04")
    assert alerts[0].trade_date == DAY.isoformat()


def test_unknown_contract_while_it_trades_alerts_and_keeps_the_day_open(reference: ReferenceData) -> None:
    bus, completed = _execute(reference, WHILE_TRADING)

    assert completed
    assert bus.finals == []
    assert [alert.kind for _, alert in bus.published] == [AlertKind.DAY_NOT_FINAL]


def test_unknown_contract_while_it_trades_alerts_once_per_service_start(
    reference: ReferenceData,
) -> None:
    bus = DailyBus(reference.registry, None)
    clock = StepClock(WHILE_TRADING)
    observer = FetchObserver(UnknownFetcher(WHILE_TRADING), RetryConfig().tries)
    backfill = DayBackfill(
        observer,
        StoreClient(bus, reference.registry),
        AlertPublisher(bus),
        windows_for(reference),
        clock,
    )
    contract = _contract(reference)

    first = asyncio.run(backfill.run(contract, DAY))
    second = asyncio.run(backfill.run(contract, DAY))

    assert first.reported and second.reported
    assert bus.finals == []
    assert [alert.kind for _, alert in bus.published] == [AlertKind.DAY_NOT_FINAL]


def test_unknown_contract_without_stored_bars_is_marked_final_without_alert(reference: ReferenceData) -> None:
    bus, completed = _execute(reference, AFTER_EXPIRY)

    assert completed
    assert len(bus.finals) == 1
    assert bus.finals[0].trade_date == DAY.isoformat()
    assert bus.published == []


@pytest.mark.parametrize("status", [DayStatus.IN_PROGRESS, DayStatus.NO_DATA])
def test_a_status_that_does_not_prove_bars_leaves_the_contract_unheld(
    reference: ReferenceData, status: DayStatus
) -> None:
    options = BusOptions(status_days={(TEST_SYMBOL, "2026-04"): (status_day(DAY, status),)})

    bus, completed = _execute(reference, AFTER_EXPIRY, options)

    assert completed
    assert len(bus.finals) == 1
    assert bus.published == []


@pytest.mark.parametrize("status", [DayStatus.COMPLETE, DayStatus.PARTIAL, DayStatus.FINAL_WITH_GAPS])
def test_a_status_that_proves_bars_holds_the_contract(reference: ReferenceData, status: DayStatus) -> None:
    options = BusOptions(status_days={(TEST_SYMBOL, "2026-04"): (status_day(DAY, status),)})

    bus, completed = _execute(reference, AFTER_EXPIRY, options)

    assert completed
    assert bus.finals == []
    assert [alert.kind for _, alert in bus.published] == [AlertKind.DAY_NOT_FINAL]
