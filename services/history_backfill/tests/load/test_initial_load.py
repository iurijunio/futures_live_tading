from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from backfill_support import TEST_SYMBOL, session_bounds
from contracts.bar_store import MAX_BARS_PER_BATCH
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.day import DayBackfill
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import (
    ContractStatuses,
    FailingPublisher,
    LoadBus,
    LoadFetcher,
    days_with_status,
)

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
STATUS_PASSES = 2
ALL_DAYS_FLOOR = {TEST_SYMBOL: date(2026, 1, 1)}
RETRY_TRIES = 3
BRIDGE_FAILURE_LIMIT = 3


@dataclass(frozen=True, slots=True)
class RunOptions:
    earliest: Mapping[str, date] = field(default_factory=dict)
    page_size: int | None = None
    fetcher: LoadFetcher | None = None
    empty_days: frozenset[date] = frozenset()
    final_errors: frozenset[date] = frozenset()
    publisher: AlertPublisher | FailingPublisher | None = None


def contracts(reference: ReferenceData) -> dict[str, Contract]:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return {item.expiry: item for item in generate_contracts(instrument, calendar, 2026, 2026)}


def statuses_for(
    reference: ReferenceData,
    status_by_expiry: Mapping[str, Callable[[date], DayStatus]],
) -> ContractStatuses:
    result: ContractStatuses = {}
    for expiry, contract in contracts(reference).items():
        if expiry in status_by_expiry:
            result[(contract.symbol, expiry)] = days_with_status(
                reference, contract, status_by_expiry[expiry]
            )
    return result


def run_load(
    reference: ReferenceData,
    statuses: ContractStatuses,
    options: RunOptions | None = None,
) -> tuple[LoadBus, LoadFetcher]:
    options = options or RunOptions()
    bus = LoadBus(
        reference.registry,
        statuses,
        page_size=options.page_size,
        empty_days=options.empty_days,
        final_errors=options.final_errors,
    )
    fetcher = options.fetcher or LoadFetcher()
    store = StoreClient(bus, reference.registry)

    def clock() -> int:
        return NOW_NS

    observer = FetchObserver(fetcher, RETRY_TRIES)
    alerts = options.publisher or AlertPublisher(bus)
    backfill = DayBackfill(observer, store, alerts, reference, clock)
    planner = LoadPlanner(store, reference, options.earliest, clock)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), BRIDGE_FAILURE_LIMIT)
    asyncio.run(InitialLoad(planner, backfill, watch).run())
    return bus, fetcher


def starts(reference: ReferenceData, days: tuple[date, ...]) -> list[int]:
    return [session_bounds(reference, day)[0] for day in days]


def test_newest_contract_and_day_are_loaded_first(load_reference: ReferenceData) -> None:
    newer_days = (date(2026, 4, 2), date(2026, 4, 1))
    older_days = (date(2026, 1, 5), date(2026, 1, 2))
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: DayStatus.NO_DATA if day in newer_days else DayStatus.FINAL,
            "2026-01": lambda day: DayStatus.NO_DATA if day in older_days else DayStatus.FINAL,
        },
    )

    bus, fetcher = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR))

    assert [call[:2] for call in fetcher.calls] == [
        (TEST_SYMBOL, expiry) for expiry in ("2026-04", "2026-04", "2026-01", "2026-01")
    ]
    assert [call[2] for call in fetcher.calls] == starts(load_reference, newer_days + older_days)
    assert len(bus.writes) == len(newer_days) + len(older_days)
    assert len(bus.finals) == len(newer_days) + len(older_days)
    assert all(
        item.fetch_record is not None and 0 < len(item.bars) <= MAX_BARS_PER_BATCH for item in bus.writes
    )


def test_empty_days_between_bars_do_not_stop_the_walk_back(load_reference: ReferenceData) -> None:
    days = (date(2026, 4, 6), date(2026, 4, 2), date(2026, 4, 1))
    empty = date(2026, 4, 2)
    statuses = statuses_for(
        load_reference,
        {"2026-04": lambda day: DayStatus.NO_DATA if day in days else DayStatus.FINAL},
    )
    fetcher = LoadFetcher(empty_starts=frozenset({session_bounds(load_reference, empty)[0]}))
    options = RunOptions(
        earliest=ALL_DAYS_FLOOR,
        fetcher=fetcher,
        empty_days=frozenset({empty}),
    )

    bus, used_fetcher = run_load(load_reference, statuses, options)

    assert [call[2] for call in used_fetcher.calls] == starts(load_reference, days)
    assert [item.trade_date for item in bus.finals] == [day.isoformat() for day in days]


def test_contract_final_without_bars_stops_older_contracts(load_reference: ReferenceData) -> None:
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda _day: DayStatus.FINAL_NO_DATA,
            "2026-01": lambda _day: DayStatus.NO_DATA,
        },
    )

    bus, fetcher = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR))

    assert fetcher.calls == []
    assert [item.contract.expiry for item in bus.status_requests] == ["2026-04"]


def test_in_progress_day_does_not_stop_the_walk(load_reference: ReferenceData) -> None:
    open_day = date(2026, 4, 7)
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: (
                DayStatus.IN_PROGRESS
                if day == open_day
                else DayStatus.CLOSED
                if day == date(2026, 4, 3)
                else DayStatus.FINAL_NO_DATA
            ),
            "2026-01": lambda _day: DayStatus.NO_DATA,
        },
    )

    bus, fetcher = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR))

    assert any(item.contract.expiry == "2026-01" for item in bus.status_requests)
    assert fetcher.calls and all(call[1] == "2026-01" for call in fetcher.calls)


def test_contract_fetched_empty_stops_older_contracts(load_reference: ReferenceData) -> None:
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: DayStatus.CLOSED if day == date(2026, 4, 3) else DayStatus.NO_DATA,
            "2026-01": lambda _day: DayStatus.NO_DATA,
        },
    )
    days = tuple(date.fromisoformat(item.trade_date) for item in statuses[(TEST_SYMBOL, "2026-04")])
    options = RunOptions(
        earliest=ALL_DAYS_FLOOR,
        fetcher=LoadFetcher(empty_starts=frozenset(starts(load_reference, days))),
        empty_days=frozenset(days),
    )

    bus, fetcher = run_load(load_reference, statuses, options)

    assert all(call[1] == "2026-04" for call in fetcher.calls)
    assert all(item.contract.expiry == "2026-04" for item in bus.status_requests)


def test_contract_with_final_days_and_empty_pending_days_continues(
    load_reference: ReferenceData,
) -> None:
    pending = (date(2026, 4, 2), date(2026, 4, 1))
    older_pending = date(2026, 1, 5)
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL,
            "2026-01": lambda day: DayStatus.NO_DATA if day == older_pending else DayStatus.FINAL,
        },
    )
    options = RunOptions(
        earliest=ALL_DAYS_FLOOR,
        fetcher=LoadFetcher(empty_starts=frozenset(starts(load_reference, pending))),
        empty_days=frozenset(pending),
    )

    bus, fetcher = run_load(load_reference, statuses, options)

    assert any(item.contract.expiry == "2026-01" for item in bus.status_requests)
    assert any(call[1] == "2026-01" for call in fetcher.calls)


def test_earliest_date_stops_the_walk(load_reference: ReferenceData) -> None:
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda _day: DayStatus.FINAL,
            "2026-01": lambda _day: DayStatus.FINAL,
        },
    )

    bus, fetcher = run_load(
        load_reference,
        statuses,
        RunOptions(earliest={TEST_SYMBOL: date(2026, 2, 1)}),
    )

    assert [item.contract.expiry for item in bus.status_requests] == ["2026-04"]
    assert fetcher.calls == []


def test_final_and_calendar_days_are_skipped(load_reference: ReferenceData) -> None:
    pending = date(2026, 4, 2)
    skipped = {
        date(2026, 3, 31): DayStatus.NOT_LISTED,
        date(2026, 4, 1): DayStatus.FINAL,
        date(2026, 4, 3): DayStatus.CLOSED,
        date(2026, 4, 6): DayStatus.EXPIRED,
        date(2026, 4, 7): DayStatus.IN_PROGRESS,
    }
    statuses = statuses_for(
        load_reference,
        {"2026-04": lambda day: DayStatus.NO_DATA if day == pending else skipped.get(day, DayStatus.FINAL)},
    )

    bus, fetcher = run_load(
        load_reference,
        statuses,
        RunOptions(earliest={TEST_SYMBOL: date(2026, 4, 1)}),
    )

    assert [call[2] for call in fetcher.calls] == starts(load_reference, (pending,))
    assert len(bus.writes) == 1 and len(bus.finals) == 1


def test_restart_pages_status_and_fetches_only_pending_days(load_reference: ReferenceData) -> None:
    contract = contracts(load_reference)["2026-04"]
    pending = (date(2026, 4, 2), date(2026, 4, 1))
    complete = (date(2026, 3, 31), date(2026, 4, 6))
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: (
                DayStatus.NO_DATA
                if day in pending
                else DayStatus.FINAL
                if day in complete
                else DayStatus.PARTIAL
                if day == date(2026, 4, 7)
                else DayStatus.FINAL_WITH_GAPS
            )
        },
    )

    bus, fetcher = run_load(
        load_reference,
        statuses,
        RunOptions(earliest=ALL_DAYS_FLOOR, page_size=1),
    )
    first_dates = [
        date.fromisoformat(item.first_trade_date)
        for item in bus.status_requests
        if item.contract.expiry == "2026-04"
    ]

    assert len(first_dates) >= len(statuses[(TEST_SYMBOL, "2026-04")])
    assert first_dates[0] == contract.first_minute.date()
    assert first_dates.count(contract.first_minute.date()) >= STATUS_PASSES
    assert first_dates[-1] == contract.last_minute.date()
    assert [call[2] for call in fetcher.calls] == starts(load_reference, (date(2026, 4, 7), *pending))


def test_failed_alert_publish_does_not_stop_the_load(load_reference: ReferenceData) -> None:
    pending = (date(2026, 4, 2), date(2026, 4, 1))
    statuses = statuses_for(
        load_reference,
        {"2026-04": lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL},
    )

    bus, fetcher = run_load(
        load_reference,
        statuses,
        RunOptions(
            earliest=ALL_DAYS_FLOOR,
            publisher=FailingPublisher(),
            final_errors=frozenset({pending[0]}),
        ),
    )

    assert [call[2] for call in fetcher.calls] == starts(load_reference, pending)
    assert len(bus.finals) == len(pending) and bus.published == []
