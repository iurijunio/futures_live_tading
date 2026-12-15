from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

from backfill_support import TEST_SYMBOL, windows_for
from contracts.alerts import AlertKind, decode_alert
from contracts.reference import ReferenceData
from daily_support import make_daily_market
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from domain_bus import trading_days
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import LoadBus, days_with_status

TRADING_NOW_NS = to_ns(datetime(2026, 4, 10, 12, tzinfo=UTC))
TRIES = 3
LIMIT = 2
NEWER_DAYS = (date(2026, 4, 6), date(2026, 4, 2))
OLDER_DAYS = (date(2026, 1, 5),)
ANSWER = FetchOutcome(True, True, True, 1, TRADING_NOW_NS)
UNKNOWN = FetchOutcome(True, True, True, 1, TRADING_NOW_NS, unknown_contract=True)
DOWN = FetchOutcome(False, False, False, TRIES, TRADING_NOW_NS)


class AnswerFetcher:
    """Answers each request from `answer(symbol, expiry)`."""

    def __init__(self, answer: Callable[[str, str], FetchOutcome]) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry))
        return FetchResult((), self.answer(symbol, expiry))


def _contracts(reference: ReferenceData, symbol: str, years: tuple[int, ...]) -> list[Contract]:
    instrument = reference.registry.get(symbol)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return [item for year in years for item in generate_contracts(instrument, calendar, year, year)]


def _bus(
    reference: ReferenceData,
    years: tuple[int, ...],
    rule: Callable[[Contract, date], DayStatus],
) -> LoadBus:
    statuses = {}
    for symbol in reference.registry.symbols():
        for contract in _contracts(reference, symbol, years):
            statuses[(symbol, contract.expiry)] = days_with_status(
                reference, contract, lambda day, item=contract: rule(item, day)
            )
    return LoadBus(reference.registry, statuses)


def _run(
    reference: ReferenceData,
    bus: LoadBus,
    fetcher: AnswerFetcher,
    earliest: dict[str, date],
) -> bool:
    store = StoreClient(bus, reference.registry)
    alerts = AlertPublisher(bus)

    def clock() -> int:
        return TRADING_NOW_NS

    observer = FetchObserver(fetcher, TRIES)
    backfill = DayBackfill(observer, store, alerts, windows_for(reference), clock)
    planner = LoadPlanner(store, windows_for(reference), earliest, clock, 1)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), LIMIT)
    return asyncio.run(InitialLoad(planner, backfill, observer, watch).run())


def _alert_kinds(bus: LoadBus) -> list[tuple[AlertKind, str | None, str | None]]:
    return [
        (alert.kind, None if alert.contract is None else alert.contract.symbol, alert.trade_date)
        for alert in (decode_alert(payload) for _, payload in bus.published)
    ]


def test_an_unknown_answer_for_a_trading_contract_alerts_and_goes_on_with_older_contracts(
    load_reference: ReferenceData,
) -> None:
    bus = _bus(load_reference, (2026,), lambda contract, day: DayStatus.NO_DATA)
    fetcher = AnswerFetcher(lambda symbol, expiry: UNKNOWN)

    completed = _run(load_reference, bus, fetcher, {TEST_SYMBOL: date(2026, 1, 1)})

    assert completed is True
    assert fetcher.calls == [(TEST_SYMBOL, "2026-04"), (TEST_SYMBOL, "2026-01")]
    assert {item.contract.expiry for item in bus.finals} == {"2026-01"}
    assert [kind for kind, _, _ in _alert_kinds(bus)] == [AlertKind.DAY_NOT_FINAL]


def test_a_setup_fault_stops_only_its_symbol(tmp_path: Path) -> None:
    reference = make_daily_market(tmp_path / "market")
    first, second = reference.registry.symbols()[0], reference.registry.symbols()[1]
    bus = _bus(reference, (2026,), lambda contract, day: DayStatus.NO_DATA)
    fetcher = AnswerFetcher(lambda symbol, expiry: UNKNOWN if symbol == first else ANSWER)

    completed = _run(reference, bus, fetcher, {symbol: date(2026, 1, 1) for symbol in (first, second)})

    assert completed is True
    assert [item for item in bus.finals if item.contract.symbol == first] == []
    assert [item for item in bus.finals if item.contract.symbol == second] != []


def test_a_bridge_stop_still_stops_every_symbol(tmp_path: Path) -> None:
    reference = make_daily_market(tmp_path / "market")
    first, second = reference.registry.symbols()[0], reference.registry.symbols()[1]
    bus = _bus(reference, (2026,), lambda contract, day: DayStatus.NO_DATA)
    fetcher = AnswerFetcher(lambda symbol, expiry: DOWN)

    completed = _run(reference, bus, fetcher, {symbol: date(2026, 1, 1) for symbol in (first, second)})

    assert completed is False
    assert {symbol for symbol, _ in fetcher.calls} == {first}


def test_an_expired_contract_with_stored_bars_that_answers_unknown_does_not_stop_the_walk(
    load_reference: ReferenceData,
) -> None:
    contracts = _contracts(load_reference, TEST_SYMBOL, (2025, 2026))
    stored: dict[str, date] = {}
    for contract in contracts:
        if contract.expiry in ("2026-04", "2026-01"):
            listed = [
                day for day in trading_days(load_reference, contract) if day >= contract.active_from.date()
            ]
            stored[contract.expiry] = listed[len(listed) // 2]

    def rule(contract: Contract, day: date) -> DayStatus:
        return DayStatus.FINAL if day == stored.get(contract.expiry) else DayStatus.NO_DATA

    bus = _bus(load_reference, (2025, 2026), rule)
    fetcher = AnswerFetcher(lambda symbol, expiry: UNKNOWN if expiry == "2026-01" else ANSWER)

    completed = _run(load_reference, bus, fetcher, {TEST_SYMBOL: date(2025, 1, 1)})

    assert completed is True
    assert [item for item in bus.finals if item.contract.expiry == "2026-01"] == []
    assert [kind for kind, _, _ in _alert_kinds(bus)] != []
    assert "2025-04" in {expiry for _, expiry in fetcher.calls}
    assert [item for item in bus.finals if item.contract.expiry == "2025-04"] != []
