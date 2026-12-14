from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime

from backfill_support import TEST_SYMBOL, session_bounds
from contracts.alerts import AlertKind, decode_alert
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import LoadBus, LoadFetcher, days_with_status

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
TRIES = 3
LIMIT = 2
NEWEST_DAYS = (date(2026, 4, 6), date(2026, 4, 2), date(2026, 4, 1))
OLDER_DAYS = (date(2026, 1, 5), date(2026, 1, 2))
FLOOR = {TEST_SYMBOL: date(2026, 1, 1)}


class DownFetcher:
    """A bridge that answers nothing: every request ends incomplete after all its tries."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        return FetchResult((), FetchOutcome(False, False, False, TRIES, NOW_NS))


def _contracts(reference: ReferenceData) -> dict[str, Contract]:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return {item.expiry: item for item in generate_contracts(instrument, calendar, 2026, 2026)}


def _statuses(pending: tuple[date, ...]) -> Callable[[date], DayStatus]:
    return lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL


def _bus(reference: ReferenceData) -> LoadBus:
    contracts = _contracts(reference)
    statuses = {
        (TEST_SYMBOL, "2026-04"): days_with_status(reference, contracts["2026-04"], _statuses(NEWEST_DAYS)),
        (TEST_SYMBOL, "2026-01"): days_with_status(reference, contracts["2026-01"], _statuses(OLDER_DAYS)),
    }
    return LoadBus(reference.registry, statuses)


def _run(reference: ReferenceData, bus: LoadBus, fetcher: DownFetcher | LoadFetcher) -> bool:
    store = StoreClient(bus, reference.registry)
    alerts = AlertPublisher(bus)

    def clock() -> int:
        return NOW_NS

    observer = FetchObserver(fetcher, TRIES)
    backfill = DayBackfill(observer, store, alerts, reference, clock)
    planner = LoadPlanner(store, reference, FLOOR, clock)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), LIMIT)
    return asyncio.run(InitialLoad(planner, backfill, watch).run())


def _starts(reference: ReferenceData, days: tuple[date, ...]) -> list[int]:
    return [session_bounds(reference, day)[0] for day in days]


def test_bridge_down_stops_the_load_after_the_limit_and_alerts(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    fetcher = DownFetcher()

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert [call[:2] for call in fetcher.calls] == [(TEST_SYMBOL, "2026-04")] * LIMIT
    assert [call[2] for call in fetcher.calls] == _starts(load_reference, NEWEST_DAYS[:LIMIT])
    alerts = [decode_alert(payload) for _, payload in bus.published]
    assert [alert.kind for alert in alerts] == [AlertKind.BRIDGE_UNREACHABLE]
    assert alerts[0].contract is None
    assert "2 bridge requests failed in a row" in alerts[0].detail
    assert bus.finals == []


def test_the_next_start_resumes_the_load_where_it_stopped(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    _run(load_reference, bus, DownFetcher())
    healthy = LoadFetcher()

    completed = _run(load_reference, bus, healthy)

    assert completed is True
    assert [call[2] for call in healthy.calls] == _starts(load_reference, NEWEST_DAYS + OLDER_DAYS)
    assert len(bus.finals) == len(NEWEST_DAYS) + len(OLDER_DAYS)
