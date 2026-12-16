from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from backfill_support import (
    NS_PER_MINUTE,
    TEST_SYMBOL,
    bar,
    make_market,
    reference_from,
    session_bounds,
    windows_for,
)
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import expected_minutes
from domain.expiry import Contract, shift_month
from domain_bus import DomainLoadBus, contract_for, trading_days
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import DATA_STATUSES, AlertPublisher, StoreClient

NOW_NS = to_ns(datetime(2026, 4, 10, 12, tzinfo=UTC))
TRIES = 3
BARS_PER_DAY = 3
FLOOR = {TEST_SYMBOL: date(2024, 1, 1)}
NEWER = "2026-04"
OLDER = "2026-01"
EARLIER = "2025-04"
EMPTY_OR_CLOSED = frozenset({DayStatus.FINAL_NO_DATA, DayStatus.CLOSED})
# Days older than one expiry cycle of empty months are never asked, so the store keeps them as they are.
NOT_YET_ASKED = frozenset({DayStatus.NO_DATA})


class FirstBarFetcher:
    """The data source answers with the sessions from each contract's first bar on, within the range."""

    def __init__(self, reference: ReferenceData, first_bar: dict[str, int]) -> None:
        self.reference = reference
        self.first_bar = first_bar
        self.calls: list[tuple[str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((expiry, start, end))
        first = self.first_bar.get(expiry)
        bars: list[object] = []
        if first is not None:
            for day in _sessions_between(self.reference, start, end):
                session_start, _ = session_bounds(self.reference, day)
                if session_start < first:
                    continue
                bars.extend(
                    bar(session_start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
                    for index in range(BARS_PER_DAY)
                )
        return FetchResult(tuple(bars), FetchOutcome(True, True, True, 1, NOW_NS))  # type: ignore[arg-type]

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)


def _sessions_between(reference: ReferenceData, start: int, end: int) -> list[date]:
    schedule = reference.calendar_groups[reference.registry.get(TEST_SYMBOL).calendar_group]
    day = bar_datetime(start).date() - timedelta(days=1)
    last = bar_datetime(end).date()
    days: list[date] = []
    while day <= last:
        if expected_minutes(day, schedule) and _session_in(reference, day, start, end):
            days.append(day)
        day += timedelta(days=1)
    return days


def _session_in(reference: ReferenceData, day: date, start: int, end: int) -> bool:
    session_start, session_end = session_bounds(reference, day)
    return session_start < end and session_end > start


def _first_day(reference: ReferenceData, expiry: str) -> date:
    """First trading day of the month two months before the expiry month: a month before the expiry month."""
    year, month = shift_month(int(expiry[:4]), int(expiry[5:7]), -2)
    day = date(year, month, 1)
    schedule = reference.calendar_groups[reference.registry.get(TEST_SYMBOL).calendar_group]
    while not expected_minutes(day, schedule):
        day += timedelta(days=1)
    return day


def _first_bar(reference: ReferenceData, expiry: str) -> int:
    return session_bounds(reference, _first_day(reference, expiry))[0]


def _run(
    reference: ReferenceData,
    bus: DomainLoadBus,
    fetcher: FirstBarFetcher,
    now_ns: int = NOW_NS,
    floor: dict[str, date] | None = None,
) -> bool:
    store = StoreClient(bus, reference.registry)
    alerts = AlertPublisher(bus)

    def clock() -> int:
        return now_ns

    observer = FetchObserver(fetcher, TRIES)
    backfill = DayBackfill(observer, store, alerts, windows_for(reference), clock)
    planner = LoadPlanner(store, windows_for(reference), FLOOR if floor is None else floor, clock, 1)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), 3)
    return asyncio.run(InitialLoad(planner, backfill, observer, watch).run())


def _days_before(reference: ReferenceData, contract: Contract, first_bar: int) -> list[date]:
    return [
        day for day in trading_days(reference, contract) if session_bounds(reference, day)[1] <= first_bar
    ]


def _statuses(bus: DomainLoadBus, expiry: str, days: list[date]) -> set[DayStatus]:
    return {bus.status_of(TEST_SYMBOL, expiry, day) for day in days}


def test_days_before_the_first_bar_are_marked_empty_and_not_asked_again(
    load_reference: ReferenceData,
) -> None:
    reference = load_reference
    bus = DomainLoadBus(reference, datetime.fromtimestamp(NOW_NS / 1e9, tz=UTC))
    first = {expiry: _first_bar(reference, expiry) for expiry in (NEWER, OLDER)}

    assert _run(reference, bus, FirstBarFetcher(reference, first))

    contract = contract_for(reference, TEST_SYMBOL, NEWER)
    before = _days_before(reference, contract, first[NEWER])
    statuses = _statuses(bus, NEWER, before)
    assert statuses <= EMPTY_OR_CLOSED | NOT_YET_ASKED
    assert DayStatus.FINAL_NO_DATA in statuses
    answered = [day for day in before if bus.status_of(TEST_SYMBOL, NEWER, day) is DayStatus.FINAL_NO_DATA]

    restarted_run = FirstBarFetcher(reference, first)
    assert _run(reference, bus, restarted_run)

    for expiry, start, end in restarted_run.calls:
        if expiry == NEWER:
            assert not any(_session_in(reference, day, start, end) for day in answered)


def test_each_contract_keeps_its_bars_from_the_first_day_including_months_before_expiry(
    load_reference: ReferenceData,
) -> None:
    reference = load_reference
    bus = DomainLoadBus(reference, datetime.fromtimestamp(NOW_NS / 1e9, tz=UTC))
    first = {expiry: _first_bar(reference, expiry) for expiry in (NEWER, OLDER, EARLIER)}

    _run(reference, bus, FirstBarFetcher(reference, first))

    for expiry in (NEWER, OLDER, EARLIER):
        contract = contract_for(reference, TEST_SYMBOL, expiry)
        stored = [
            day
            for day in trading_days(reference, contract)
            if session_bounds(reference, day)[0] >= first[expiry]
        ]
        assert stored, expiry
        assert bus.status_of(TEST_SYMBOL, expiry, _first_day(reference, expiry)) in DATA_STATUSES, expiry
        assert DayStatus.FINAL_NO_DATA not in _statuses(bus, expiry, stored), expiry
        before = _statuses(bus, expiry, _days_before(reference, contract, first[expiry]))
        assert before <= EMPTY_OR_CLOSED | NOT_YET_ASKED, expiry
        assert DayStatus.FINAL_NO_DATA in before, expiry


def test_a_contract_with_bars_five_months_before_expiry_is_asked_by_month(
    load_reference: ReferenceData,
) -> None:
    reference = load_reference
    bus = DomainLoadBus(reference, bar_datetime(NOW_NS))
    contract = contract_for(reference, TEST_SYMBOL, NEWER)
    days = trading_days(reference, contract)
    start_day = date(2025, 11, 1)  # five months before the expiry month: the first bar of the contract
    first = {NEWER: session_bounds(reference, next(item for item in days if item >= start_day))[0]}
    fetcher = FirstBarFetcher(reference, first)

    _run(reference, bus, fetcher)

    newer_calls = [call for call in fetcher.calls if call[0] == NEWER]
    month_span = 20 * 24 * 3600 * 1_000_000_000  # a request covers a calendar month, not a day
    assert all(
        end - start > month_span for _, start, end in newer_calls[1:]
    )  # the first is this month, so partial
    assert len(newer_calls) < len(days) // 4
    stored = [day for day in days if session_bounds(reference, day)[0] >= first[NEWER]]
    assert DayStatus.FINAL_NO_DATA not in _statuses(bus, NEWER, stored)


def test_a_year_without_a_holiday_table_is_answered_once_and_not_asked_again(tmp_path: Path) -> None:
    market = make_market(tmp_path / "market", months=(1, 4))
    reference = reference_from(market)
    now_ns = to_ns(datetime(2018, 12, 14, 12, tzinfo=UTC))
    bus = DomainLoadBus(reference, bar_datetime(now_ns))
    first = {"2018-04": session_bounds(reference, _first_day(reference, "2018-04"))[0]}

    _run(
        reference,
        bus,
        FirstBarFetcher(reference, first),
        now_ns=now_ns,
        floor={TEST_SYMBOL: date(2017, 1, 1)},
    )
    second = FirstBarFetcher(reference, first)
    _run(reference, bus, second, now_ns=now_ns, floor={TEST_SYMBOL: date(2017, 1, 1)})

    assert [call for call in second.calls if call[0] == "2018-01"] == []


def test_a_contract_listed_before_its_previous_expiry_is_walked_before_the_listed_ones(
    tmp_path: Path,
) -> None:
    market = make_market(tmp_path / "market", months=(1, 4, 7))
    reference = reference_from(market)
    bus = DomainLoadBus(reference, bar_datetime(NOW_NS))
    early = session_bounds(reference, date(2026, 2, 2))[0]
    fetcher = FirstBarFetcher(reference, {"2026-07": early, NEWER: _first_bar(reference, NEWER)})

    _run(reference, bus, fetcher)

    order = [expiry for expiry, _, _ in fetcher.calls]
    assert order.index("2026-07") < order.index(NEWER)
    assert NEWER in order
