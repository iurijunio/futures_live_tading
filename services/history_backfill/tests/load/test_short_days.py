from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime

import pytest
from backfill_support import NS_PER_MINUTE, TEST_SYMBOL, bar, session_bounds, windows_for
from contracts.alerts import AlertKind, decode_alert
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bars import to_ns
from domain_bus import DomainLoadBus, contract_for
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.holes.short_days import ShortDayRetry, ShortDayRule, find_short_days
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import sessions_between

EXPIRY = "2026-04"
SHORT = date(2026, 3, 11)
FLOOR = date(2026, 3, 2)
NOW_NS = to_ns(datetime(2026, 3, 21, 12, tzinfo=UTC))
FULL, FEW, THIN = 1380, 122, 20
RULE = ShortDayRule(ratio=0.5, tries=2)


class ServerFetcher:
    """One source server: `counts` says how many bars it holds for a day, `full` for the others."""

    def __init__(self, reference: ReferenceData, counts: dict[date, int], full: int = FULL) -> None:
        self.reference = reference
        self.counts = counts
        self.full = full
        self.asked: list[date] = []
        self.connected = True

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch_range(symbol, expiry, start, end)

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        days = sessions_between(self.reference, symbol, start, end) if expiry == EXPIRY else []
        if len(days) == 1:
            self.asked.append(days[0])
        bars = [
            bar(session_bounds(self.reference, day)[0] + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
            for day in days
            for index in range(self.counts.get(day, self.full))
        ]
        return FetchResult(tuple(bars), FetchOutcome(self.connected, self.connected, True, 1, NOW_NS))


class Run:
    """Keeps one load alive across runs, as the service does between its daily runs."""

    def __init__(self, reference: ReferenceData, fetcher: ServerFetcher) -> None:
        self.bus = DomainLoadBus(reference, bar_datetime(NOW_NS))
        store = StoreClient(self.bus, reference.registry)
        alerts = AlertPublisher(self.bus)
        observer = FetchObserver(fetcher)
        windows = windows_for(reference)
        self.load = InitialLoad(
            LoadPlanner(store, windows, {TEST_SYMBOL: FLOOR}, lambda: NOW_NS, 1),
            DayBackfill(observer, store, alerts, windows, lambda: NOW_NS),
            observer,
            BridgeWatch(observer, AlertReporter(alerts, lambda: NOW_NS), 3),
            ShortDayRetry(RULE),
        )

    def again(self) -> None:
        assert asyncio.run(self.load.run())

    def alerts(self) -> list[str]:
        sent = [decode_alert(payload) for _, payload in self.bus.published]
        return [alert.detail for alert in sent if alert.kind is AlertKind.SOURCE_HOLE]


def _events(capsys: pytest.CaptureFixture[str], name: str) -> list[dict[str, object]]:
    entries = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return [item for item in entries if item["event"] == name]


@pytest.mark.parametrize("held", [FEW, 0])
def test_a_short_day_is_completed_when_another_server_answers(
    load_reference: ReferenceData, capsys: pytest.CaptureFixture[str], held: int
) -> None:
    fetcher = ServerFetcher(load_reference, {SHORT: held})
    run = Run(load_reference, fetcher)
    run.again()
    fetcher.counts = {}  # the source connected to a server that holds the whole day
    fetcher.asked.clear()

    run.again()
    run.again()

    assert fetcher.asked == [SHORT]
    assert [item["bars"] for item in _events(capsys, "short_day_filled")] == [FULL]
    assert [item.force for item in run.bus.writes if len(item.bars) == FULL][-1]
    assert run.alerts() == []


def test_a_day_that_stays_short_is_alerted_once_and_not_asked_again(
    load_reference: ReferenceData,
) -> None:
    fetcher = ServerFetcher(load_reference, {SHORT: FEW})
    run = Run(load_reference, fetcher)

    for _ in range(RULE.tries + 2):
        run.again()

    assert fetcher.asked == [SHORT] * RULE.tries
    assert run.alerts() == [f"days still short for {TEST_SYMBOL} after 2 tries: {EXPIRY}: 2026-03-11"]


def test_a_better_answer_that_is_still_short_does_not_force_the_store(load_reference: ReferenceData) -> None:
    fetcher = ServerFetcher(load_reference, {SHORT: 0})
    run = Run(load_reference, fetcher)
    run.again()
    fetcher.counts = {SHORT: FEW}

    run.again()

    assert [item.force for item in run.bus.writes if len(item.bars) == FEW] == [False]


def test_thin_trading_is_not_short(load_reference: ReferenceData) -> None:
    fetcher = ServerFetcher(load_reference, {SHORT: 1}, full=THIN)

    Run(load_reference, fetcher).again()

    assert fetcher.asked == []


def test_neighbours_decide_what_is_short(load_reference: ReferenceData) -> None:
    contract = contract_for(load_reference, TEST_SYMBOL, EXPIRY)
    before, after = date(2026, 3, 10), date(2026, 3, 12)

    def found(count: int) -> list[date]:
        counts = {before: 1380, SHORT: count, after: 1000}
        return [day.trade_date for day in find_short_days(contract, counts, load_reference, RULE.ratio)]

    assert found(499) == [SHORT]
    assert found(500) == []


def test_early_close_is_not_a_neighbour(load_reference: ReferenceData) -> None:
    contract = contract_for(load_reference, TEST_SYMBOL, EXPIRY)
    counts = {
        date(2026, 4, 2): 1380,
        date(2026, 4, 3): 915,  # Good Friday, early close
        date(2026, 4, 6): 0,
        date(2026, 4, 7): 491,
        date(2026, 4, 8): 1380,
    }

    found = [day.trade_date for day in find_short_days(contract, counts, load_reference, RULE.ratio)]

    assert found == [date(2026, 4, 6), date(2026, 4, 7)]
