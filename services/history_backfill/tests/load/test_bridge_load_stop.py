from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

from backfill_support import (
    NS_PER_MINUTE,
    TEST_SYMBOL,
    bar,
    client_config,
    make_market,
    reference_from,
    session_bounds,
    windows_for,
)
from bridge_client import BridgeClient, FakeBridge, FakeConfig
from contracts.bar_store import StatusDay
from contracts.bridge import HistoryRequest
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import CalendarStatus
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import LoadBus, days_with_status

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
RETRY = RetryConfig(first_wait=0.001, factor=2.0, tries=3)
YEARS = (2025, 2026)
KNOWN_EXPIRY = "2026-04"
UNKNOWN_EXPIRY = "2025-04"
OLDER_EXPIRY = "2025-01"
PENDING = (date(2026, 4, 2), date(2026, 4, 1))


def _clock() -> int:
    return NOW_NS


def _contracts(reference: ReferenceData) -> list[Contract]:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return [item for year in YEARS for item in generate_contracts(instrument, calendar, year, year)]


def _statuses(
    reference: ReferenceData,
    status_for: Callable[[Contract, date], DayStatus],
) -> dict[tuple[str, str], tuple[StatusDay, ...]]:
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    holidays = reference.holidays[group]

    def status(contract: Contract, day: date) -> DayStatus:
        # The store reports a holiday-closed day as CLOSED, not as a day that still needs a fetch.
        if holidays.day_kind(day) is CalendarStatus.HOLIDAY_CLOSED:
            return DayStatus.CLOSED
        return status_for(contract, day)

    return {
        (TEST_SYMBOL, contract.expiry): days_with_status(
            reference, contract, lambda day, item=contract: status(item, day)
        )
        for contract in _contracts(reference)
    }


def _trading_days(statuses: dict[tuple[str, str], tuple[StatusDay, ...]], expiry: str) -> tuple[date, ...]:
    return tuple(
        date.fromisoformat(item.trade_date)
        for item in statuses[(TEST_SYMBOL, expiry)]
        if item.status is not DayStatus.CLOSED
    )


def _session_bars(reference: ReferenceData, days: tuple[date, ...]) -> tuple:
    bars = []
    for day in days:
        start, end = session_bounds(reference, day)
        bars.extend(bar(ts) for ts in range(start, end, NS_PER_MINUTE))
    return tuple(bars)


def _run_load(
    market: Path,
    reference: ReferenceData,
    statuses: dict[tuple[str, str], tuple[StatusDay, ...]],
    config: FakeConfig,
    empty_days: frozenset[date],
) -> tuple[LoadBus, FakeBridge]:
    bus = LoadBus(reference.registry, statuses, empty_days=empty_days)
    store = StoreClient(bus, reference.registry)
    bridge_config = replace(config, registry=reference.registry)

    async def scenario() -> FakeBridge:
        bridge = FakeBridge(bridge_config)
        port = await bridge.start()
        client = BridgeClient(client_config(market, port, history_timeout=2.0))
        await client.connect()
        try:
            fetcher = DayFetcher(client, _clock, asyncio.sleep, RETRY)
            observer = FetchObserver(fetcher, RETRY.tries)
            backfill = DayBackfill(observer, store, AlertPublisher(bus), windows_for(reference), _clock)
            planner = LoadPlanner(store, windows_for(reference), {}, _clock, 1)
            watch = BridgeWatch(observer, AlertReporter(AlertPublisher(bus), _clock), 3)
            await InitialLoad(planner, backfill, observer, watch).run()
        finally:
            await client.close()
            await bridge.stop()
        return bridge

    return bus, asyncio.run(scenario())


def _requested_expiries(bridge: FakeBridge) -> list[str]:
    return [message.expiry for message in bridge.received if isinstance(message, HistoryRequest)]


def _market(tmp_path: Path) -> tuple[Path, ReferenceData]:
    market = make_market(tmp_path / "market", months=(1, 4))
    return market, reference_from(market)


def test_unknown_contract_stops_the_load_and_is_not_asked_again(tmp_path: Path) -> None:
    market, reference = _market(tmp_path)
    statuses = _statuses(
        reference,
        lambda contract, day: (
            DayStatus.NO_DATA
            if contract.expiry == UNKNOWN_EXPIRY or (contract.expiry == KNOWN_EXPIRY and day in PENDING)
            else DayStatus.FINAL
        ),
    )
    unknown_days = _trading_days(statuses, UNKNOWN_EXPIRY)
    config = FakeConfig(
        history={(TEST_SYMBOL, KNOWN_EXPIRY): _session_bars(reference, PENDING)},
        known_from=KNOWN_EXPIRY,
    )

    bus, bridge = _run_load(market, reference, statuses, config, frozenset(unknown_days))

    requested = _requested_expiries(bridge)
    assert set(requested) == {KNOWN_EXPIRY, UNKNOWN_EXPIRY}
    assert requested.count(UNKNOWN_EXPIRY) == 1  # one range request; the unknown answer ends the contract
    assert OLDER_EXPIRY not in requested
    assert requested.count(KNOWN_EXPIRY) == 1  # the pending days share one month range
    unknown_finals = [item.trade_date for item in bus.finals if item.contract.expiry == UNKNOWN_EXPIRY]
    assert unknown_finals
    assert set(unknown_finals) <= {day.isoformat() for day in unknown_days}


def test_history_with_no_bars_from_a_later_year_stops_the_load(tmp_path: Path) -> None:
    market, reference = _market(tmp_path)
    statuses = _statuses(
        reference,
        lambda contract, day: (
            DayStatus.NO_DATA
            if contract.expiry == UNKNOWN_EXPIRY or (contract.expiry == KNOWN_EXPIRY and day in PENDING)
            else DayStatus.FINAL
        ),
    )
    empty_days = _trading_days(statuses, UNKNOWN_EXPIRY)
    config = FakeConfig(history={(TEST_SYMBOL, KNOWN_EXPIRY): _session_bars(reference, PENDING)})

    _bus, bridge = _run_load(market, reference, statuses, config, frozenset(empty_days))

    requested = _requested_expiries(bridge)
    assert OLDER_EXPIRY not in requested
    # the walk asks one month range at a time until a whole expiry cycle has returned no bars
    assert 0 < requested.count(UNKNOWN_EXPIRY) <= windows_for(reference).cycle_months(TEST_SYMBOL)
