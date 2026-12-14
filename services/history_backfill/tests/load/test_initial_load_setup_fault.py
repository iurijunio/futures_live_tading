from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime

from backfill_support import TEST_SYMBOL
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
from load_support import LoadBus, days_with_status

TRADING_NOW_NS = to_ns(datetime(2026, 4, 10, 12, tzinfo=UTC))
TRIES = 3
NEWER_DAYS = (date(2026, 4, 6), date(2026, 4, 2))
OLDER_DAYS = (date(2026, 1, 5),)
UNKNOWN = FetchOutcome(True, True, True, 1, TRADING_NOW_NS, unknown_contract=True)


class UnknownFetcher:
    """A data source that does not know any contract, as after a NinjaTrader setup fault."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry))
        return FetchResult((), UNKNOWN)


def _contracts(reference: ReferenceData) -> dict[str, Contract]:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return {item.expiry: item for item in generate_contracts(instrument, calendar, 2026, 2026)}


def _bus(reference: ReferenceData) -> LoadBus:
    contracts = _contracts(reference)
    statuses = {
        (TEST_SYMBOL, "2026-04"): days_with_status(
            reference,
            contracts["2026-04"],
            lambda day: DayStatus.NO_DATA if day in NEWER_DAYS else DayStatus.FINAL,
        ),
        (TEST_SYMBOL, "2026-01"): days_with_status(
            reference,
            contracts["2026-01"],
            lambda day: DayStatus.NO_DATA if day in OLDER_DAYS else DayStatus.FINAL,
        ),
    }
    return LoadBus(reference.registry, statuses)


def test_an_unknown_answer_for_a_trading_contract_stops_before_older_contracts(
    load_reference: ReferenceData,
) -> None:
    bus = _bus(load_reference)
    store = StoreClient(bus, load_reference.registry)
    alerts = AlertPublisher(bus)
    fetcher = UnknownFetcher()

    def clock() -> int:
        return TRADING_NOW_NS

    observer = FetchObserver(fetcher, TRIES)
    backfill = DayBackfill(observer, store, alerts, load_reference, clock)
    planner = LoadPlanner(store, load_reference, {TEST_SYMBOL: date(2026, 1, 1)}, clock)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), 3)

    completed = asyncio.run(InitialLoad(planner, backfill, watch).run())

    assert completed is False
    assert fetcher.calls == [(TEST_SYMBOL, "2026-04")]
    assert bus.finals == []
    raised = [decode_alert(payload) for _, payload in bus.published]
    assert [alert.kind for alert in raised] == [AlertKind.DAY_NOT_FINAL]
    assert raised[0].trade_date == NEWER_DAYS[0].isoformat()
