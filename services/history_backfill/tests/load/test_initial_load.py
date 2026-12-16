from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from backfill_support import TEST_SYMBOL, session_bounds, windows_for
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
    SessionFetcher,
    days_with_status,
)

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
ALL_DAYS_FLOOR = {TEST_SYMBOL: date(2026, 1, 1)}
RETRY_TRIES = 3
BRIDGE_FAILURE_LIMIT = 3
MODELLED_EXPIRIES = ("2026-04", "2026-01")
PAGED_REQUESTS = 1
MARCH = 3


@dataclass(frozen=True, slots=True)
class RunOptions:
    earliest: Mapping[str, date] = field(default_factory=dict)
    page_size: int | None = None
    fetcher: SessionFetcher | None = None
    empty_days: frozenset[date] = frozenset()
    final_errors: frozenset[date] = frozenset()
    publisher: AlertPublisher | None = None
    bus: LoadBus | None = None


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
) -> tuple[LoadBus, SessionFetcher]:
    options = options or RunOptions()
    bus = options.bus or LoadBus(
        reference.registry,
        statuses,
        page_size=options.page_size,
        empty_days=options.empty_days,
        final_errors=options.final_errors,
    )
    fetcher = options.fetcher or SessionFetcher(reference)
    store = StoreClient(bus, reference.registry)

    def clock() -> int:
        return NOW_NS

    observer = FetchObserver(fetcher, RETRY_TRIES)
    alerts = options.publisher or AlertPublisher(bus)
    backfill = DayBackfill(observer, store, alerts, windows_for(reference), clock)
    planner = LoadPlanner(store, windows_for(reference), options.earliest, clock, 1)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), BRIDGE_FAILURE_LIMIT)
    asyncio.run(InitialLoad(planner, backfill, observer, watch).run())
    return bus, fetcher


def _modelled_requests(bus: LoadBus) -> list[str]:
    """Status requests for the contracts the test models; the listed 2027 contract has no statuses here."""
    return [item.contract.expiry for item in bus.status_requests if item.contract.expiry in MODELLED_EXPIRIES]


def _requested(fetcher: SessionFetcher) -> list[str]:
    """Contracts asked for, in order, one entry per range request."""
    return [expiry for _, expiry, _, _ in fetcher.calls]


def _span(reference: ReferenceData, first: date, last: date) -> tuple[int, int]:
    return session_bounds(reference, first)[0], session_bounds(reference, last)[1]


def _covered(reference: ReferenceData, fetcher: SessionFetcher, expiry: str, days: tuple[date, ...]) -> None:
    """Every pending day sits inside a range the load asked for that contract (ranges are whole months)."""
    asked = [(start, end) for _, asked_expiry, start, end in fetcher.calls if asked_expiry == expiry]
    for day in days:
        start, end = session_bounds(reference, day)
        assert any(a <= start and end <= b for a, b in asked), day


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

    assert {"2026-04", "2026-01"} <= set(_requested(fetcher))
    _covered(load_reference, fetcher, "2026-04", newer_days)
    _covered(load_reference, fetcher, "2026-01", older_days)
    assert sorted(item.trade_date for item in bus.finals) == sorted(
        day.isoformat() for day in newer_days + older_days
    )
    assert all(len(item.bars) > 0 for item in bus.writes)


def test_empty_days_between_bars_do_not_stop_the_walk_back(load_reference: ReferenceData) -> None:
    days = (date(2026, 4, 6), date(2026, 4, 2), date(2026, 4, 1))
    empty = date(2026, 4, 2)
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: DayStatus.NO_DATA if day in days else DayStatus.FINAL,
            "2026-01": lambda day: DayStatus.NO_DATA if day == date(2026, 1, 5) else DayStatus.FINAL,
        },
    )
    fetcher = SessionFetcher(load_reference, has_bars=lambda _expiry, day: day != empty)

    bus, used = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR, fetcher=fetcher))

    assert _requested(used)[0] == "2026-04"
    april = sorted(item.trade_date for item in bus.finals if item.contract.expiry == "2026-04")
    assert april == sorted(day.isoformat() for day in days)
    assert "2026-01" in _requested(used)  # the walk went on past the empty day


def test_two_contracts_final_without_bars_stop_the_symbol(load_reference: ReferenceData) -> None:
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda _day: DayStatus.FINAL_NO_DATA,
            "2026-01": lambda _day: DayStatus.FINAL_NO_DATA,
        },
    )

    bus, fetcher = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR))

    assert fetcher.calls == []
    assert set(_modelled_requests(bus)) == {"2026-04", "2026-01"}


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
                else DayStatus.FINAL
                if day.month == MARCH
                else DayStatus.FINAL_NO_DATA
            ),
            "2026-01": lambda _day: DayStatus.NO_DATA,
        },
    )

    bus, fetcher = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR))

    assert "2026-01" in {expiry for (expiry,) in ((item.contract.expiry,) for item in bus.status_requests)}
    assert _requested(fetcher) == ["2026-01"]


def test_contract_fetched_empty_still_walks_older_within_the_cycle(load_reference: ReferenceData) -> None:
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda _day: DayStatus.NO_DATA,
            "2026-01": lambda _day: DayStatus.NO_DATA,
        },
    )
    fetcher = SessionFetcher(load_reference, has_bars=lambda expiry, _day: expiry != "2026-04")

    bus, used = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR, fetcher=fetcher))

    assert set(_requested(used)) == {"2026-04", "2026-01"}
    assert set(_modelled_requests(bus)) == {"2026-04", "2026-01"}


def test_contract_with_final_days_and_empty_pending_days_continues(load_reference: ReferenceData) -> None:
    pending = (date(2026, 4, 2), date(2026, 4, 1))
    older_pending = date(2026, 1, 5)
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL,
            "2026-01": lambda day: DayStatus.NO_DATA if day == older_pending else DayStatus.FINAL,
        },
    )
    fetcher = SessionFetcher(load_reference, has_bars=lambda expiry, _day: expiry != "2026-04")

    bus, used = run_load(load_reference, statuses, RunOptions(earliest=ALL_DAYS_FLOOR, fetcher=fetcher))

    assert "2026-01" in _requested(used)
    assert any(item.contract.expiry == "2026-01" for item in bus.status_requests)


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

    assert set(_modelled_requests(bus)) == {"2026-04"}
    assert fetcher.calls == []


def test_final_and_calendar_days_are_skipped(load_reference: ReferenceData) -> None:
    pending = date(2026, 4, 2)
    skipped = {
        date(2026, 3, 31): DayStatus.FINAL_NO_DATA,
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

    assert set(_requested(fetcher)) == {"2026-04"}
    _covered(load_reference, fetcher, "2026-04", (pending,))
    assert [item.trade_date for item in bus.finals] == [pending.isoformat()]


def test_restart_pages_status_and_fetches_only_pending_days(load_reference: ReferenceData) -> None:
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
    status_requests = [item for item in bus.status_requests if item.contract.expiry == "2026-04"]

    assert (
        len(status_requests) > PAGED_REQUESTS
    )  # paged, so the store is asked again for the rest of the range
    assert set(_requested(fetcher)) == {"2026-04"}
    _covered(load_reference, fetcher, "2026-04", (date(2026, 4, 1), date(2026, 4, 2)))
    # the partial day is not final either, so it is pending and marked too; the final days are not asked
    assert sorted(item.trade_date for item in bus.finals) == sorted(
        day.isoformat() for day in (*pending, date(2026, 4, 7))
    )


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
            publisher=AlertPublisher(FailingPublisher()),
            final_errors=frozenset({pending[0]}),
        ),
    )

    assert _requested(fetcher) == ["2026-04"]
    assert sorted(item.trade_date for item in bus.finals) == sorted(day.isoformat() for day in pending)
    assert bus.published == []
