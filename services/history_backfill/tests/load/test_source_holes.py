from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from backfill_support import (
    TEST_SYMBOL,
    make_market,
    reference_from,
    session_bounds,
    status_day,
    windows_for,
)
from contracts.alerts import AlertKind, BackfillAlert, decode_alert
from contracts.reference import ReferenceData
from daily_support import make_daily_market
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import CalendarStatus, expected_minutes
from domain.expiry import ExpiryCalendar, generate_contracts
from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner, LoadScope
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import LoadBus, SessionFetcher, days_with_status
from test_initial_load import RETRY_TRIES, RunOptions, contracts, run_load, statuses_for

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
ALERTS_TWO_STARTS = 2
HOLE_ASKS = 3  # one at the start and one per daily run
SHORT_DAY = date(2026, 4, 3)
GROUP_DAYS = (
    date(2026, 4, 1),
    date(2026, 4, 2),
    SHORT_DAY,
    date(2026, 4, 6),
    date(2026, 4, 7),
)


def _hole_statuses(reference: ReferenceData) -> tuple[dict, date]:
    contract = contracts(reference)["2026-04"]
    schedule = reference.calendar_groups["equity_index"]
    holidays = reference.holidays["equity_index"]
    probe = days_with_status(reference, contract, lambda _day: DayStatus.FINAL)
    normal = [
        date.fromisoformat(item.trade_date)
        for item in probe
        if holidays.day_kind(date.fromisoformat(item.trade_date)) is CalendarStatus.NORMAL
        and expected_minutes(date.fromisoformat(item.trade_date), schedule)
    ]
    hole = normal[len(normal) // 2]
    statuses = {
        (TEST_SYMBOL, "2026-04"): days_with_status(
            reference,
            contract,
            lambda day: DayStatus.FINAL_NO_DATA if day == hole else DayStatus.FINAL,
        )
    }
    return statuses, hole


def _empty_fetcher(reference: ReferenceData) -> SessionFetcher:
    return SessionFetcher(reference, has_bars=lambda _expiry, _day: False)


def _filled_fetcher(reference: ReferenceData, hole: date) -> SessionFetcher:
    return SessionFetcher(reference, has_bars=lambda _expiry, day: day == hole)


def _alerts(bus: LoadBus) -> list[BackfillAlert]:
    return [decode_alert(payload) for _, payload in bus.published]


def _probe_statuses(reference: ReferenceData) -> dict:
    result = {}
    for symbol in reference.registry.symbols():
        instrument = reference.registry.get(symbol)
        group = instrument.calendar_group
        calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
        for contract in generate_contracts(instrument, calendar, 2026, 2026):
            result[(symbol, contract.expiry)] = days_with_status(
                reference, contract, lambda _day: DayStatus.FINAL
            )
    return result


def _bar_days(probe: dict, symbol: str) -> set[date]:
    return {
        date.fromisoformat(item.trade_date)
        for (item_symbol, _expiry), days in probe.items()
        if item_symbol == symbol
        for item in days
    }


def _common_normal_day(reference: ReferenceData, probe: dict, first: str, second: str) -> date:
    common = sorted(
        day for day in _bar_days(probe, first) & _bar_days(probe, second) if day >= date(2026, 1, 1)
    )
    for symbol in (first, second):
        group = reference.registry.get(symbol).calendar_group
        schedule = reference.calendar_groups[group]
        holidays = reference.holidays[group]
        for day in common:
            if holidays.day_kind(day) is CalendarStatus.NORMAL and expected_minutes(day, schedule):
                return day
    raise AssertionError("no common normal session in the fixture")


def test_hole_found_for_one_symbol_only(tmp_path: Path) -> None:
    reference = make_daily_market(tmp_path / "market")
    symbols = reference.registry.symbols()
    first, second = symbols[0], symbols[1]
    probe = _probe_statuses(reference)
    common = _common_normal_day(reference, probe, first, second)
    statuses = {}
    for key, days in probe.items():
        symbol = key[0]
        if symbol != first:
            statuses[key] = days
            continue
        statuses[key] = tuple(
            status_day(
                date.fromisoformat(item.trade_date),
                DayStatus.FINAL_NO_DATA if date.fromisoformat(item.trade_date) == common else DayStatus.FINAL,
                final=True,
            )
            for item in days
        )
    floor = {symbol: date(2026, 1, 1) for symbol in symbols}
    fetcher = _empty_fetcher(reference)

    bus, used = run_load(reference, statuses, RunOptions(earliest=floor, fetcher=fetcher))

    alerts = _alerts(bus)
    assert len(alerts) == 1
    assert alerts[0].kind is AlertKind.SOURCE_HOLE
    assert first in alerts[0].detail and common.isoformat() in alerts[0].detail
    assert second not in alerts[0].detail
    assert used.calls and {call[0] for call in used.calls} == {first}


def test_hole_filled_on_a_later_start(load_reference: ReferenceData) -> None:
    statuses, hole = _hole_statuses(load_reference)
    floor = {TEST_SYMBOL: date(2026, 1, 1)}
    bus, first = run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=_empty_fetcher(load_reference)),
    )
    assert len(first.calls) == 1
    assert bus.finals == []
    assert [alert.kind for alert in _alerts(bus)] == [AlertKind.SOURCE_HOLE]

    second_fetcher = _filled_fetcher(load_reference, hole)
    run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=second_fetcher, bus=bus),
    )

    assert len(second_fetcher.calls) == 1
    assert hole.isoformat() in [item.trade_date for item in bus.finals]
    assert bus.writes
    assert any(item.contract.expiry == "2026-04" for item in bus.writes)

    third_fetcher = _empty_fetcher(load_reference)
    _bus, third = run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=third_fetcher, bus=bus),
    )

    assert third.calls == []
    assert len(_alerts(bus)) == ALERTS_TWO_STARTS  # one per start where the hole was seen


def test_hole_that_stays_empty_is_asked_once_per_start(load_reference: ReferenceData) -> None:
    statuses, hole = _hole_statuses(load_reference)
    floor = {TEST_SYMBOL: date(2026, 1, 1)}
    bus, first = run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=_empty_fetcher(load_reference)),
    )
    _bus, second = run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=_empty_fetcher(load_reference), bus=bus),
    )

    assert len(first.calls) == len(second.calls) == 1
    assert [alert.kind for alert in _alerts(bus)] == [AlertKind.SOURCE_HOLE, AlertKind.SOURCE_HOLE]
    assert hole.isoformat() in _alerts(bus)[0].detail
    assert bus.finals == []


def test_day_empty_on_one_contract_is_not_a_hole(load_reference: ReferenceData) -> None:
    days = (date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8))
    statuses = {
        (TEST_SYMBOL, "2026-04"): (
            status_day(days[0], DayStatus.FINAL, final=True),
            status_day(days[1], DayStatus.FINAL_NO_DATA, final=True),
            status_day(days[2], DayStatus.FINAL, final=True),
        ),
        (TEST_SYMBOL, "2026-01"): tuple(status_day(day, DayStatus.FINAL, final=True) for day in days),
    }
    fetcher = _empty_fetcher(load_reference)

    bus, used = run_load(
        load_reference,
        statuses,
        RunOptions(earliest={TEST_SYMBOL: date(2026, 1, 1)}, fetcher=fetcher),
    )

    assert used.calls == []
    assert _alerts(bus) == []


def _group_market(path: Path, order: tuple[str, str]) -> ReferenceData:
    make_market(path, months=(1, 4))
    text = (path / "instruments.toml").read_text(encoding="utf-8")
    block = text.split("[[instruments]]\n", 1)[1].strip()
    parts = ["schema_version = 1\n\n"]
    for symbol in order:
        row = block.replace('symbol = "ZZZZ"', f'symbol = "{symbol}"')
        parts.append("[[instruments]]\n" + row + "\n\n")
    (path / "instruments.toml").write_text("".join(parts), encoding="utf-8")
    return reference_from(path)


def _short_statuses(order: tuple[str, str], hole_symbol: str | None) -> dict:
    statuses = {}
    for symbol in order:
        statuses[(symbol, "2026-04")] = tuple(
            status_day(
                day,
                DayStatus.FINAL_NO_DATA if day == SHORT_DAY and symbol == hole_symbol else DayStatus.FINAL,
                final=True,
            )
            for day in GROUP_DAYS
        )
    return statuses


def _single_symbol_short_statuses(reference: ReferenceData) -> dict:
    return {
        (TEST_SYMBOL, "2026-04"): tuple(
            status_day(
                day,
                DayStatus.FINAL_NO_DATA if day == SHORT_DAY else DayStatus.FINAL,
                final=True,
            )
            for day in GROUP_DAYS
        )
    }


@pytest.mark.parametrize("order", [("AAAA", "ZZZZ"), ("ZZZZ", "AAAA")])
def test_short_holiday_traded_by_another_group_symbol_is_a_hole_in_both_walk_orders(
    tmp_path: Path, order: tuple[str, str]
) -> None:
    reference = _group_market(tmp_path / "market", order)
    statuses = _short_statuses(order, hole_symbol="AAAA")
    floor = {symbol: date(2026, 1, 1) for symbol in order}
    fetcher = _empty_fetcher(reference)

    bus, used = run_load(reference, statuses, RunOptions(earliest=floor, fetcher=fetcher))

    alerts = _alerts(bus)
    assert len(alerts) == 1
    assert alerts[0].kind is AlertKind.SOURCE_HOLE
    assert "AAAA" in alerts[0].detail and SHORT_DAY.isoformat() in alerts[0].detail
    assert used.calls and {call[0] for call in used.calls} == {"AAAA"}


def test_short_holiday_with_nobody_trading_is_not_a_hole(tmp_path: Path) -> None:
    reference = _group_market(tmp_path / "market", ("AAAA", "ZZZZ"))
    statuses = _short_statuses(("AAAA", "ZZZZ"), hole_symbol="AAAA")
    statuses[("ZZZZ", "2026-04")] = tuple(
        status_day(day, DayStatus.FINAL_NO_DATA if day == SHORT_DAY else DayStatus.FINAL, final=True)
        for day in GROUP_DAYS
    )
    floor = {"AAAA": date(2026, 1, 1), "ZZZZ": date(2026, 1, 1)}
    fetcher = _empty_fetcher(reference)

    bus, used = run_load(reference, statuses, RunOptions(earliest=floor, fetcher=fetcher))

    assert used.calls == []
    assert _alerts(bus) == []


def test_short_holiday_in_a_one_symbol_group_is_not_a_hole(load_reference: ReferenceData) -> None:
    statuses = _single_symbol_short_statuses(load_reference)
    fetcher = _empty_fetcher(load_reference)

    bus, used = run_load(
        load_reference,
        statuses,
        RunOptions(earliest={TEST_SYMBOL: date(2026, 1, 1)}, fetcher=fetcher),
    )

    assert used.calls == []
    assert _alerts(bus) == []


def test_short_holiday_hole_filled_on_a_later_start(tmp_path: Path) -> None:
    order = ("AAAA", "ZZZZ")
    reference = _group_market(tmp_path / "market", order)
    statuses = _short_statuses(order, hole_symbol="AAAA")
    floor = {symbol: date(2026, 1, 1) for symbol in order}
    bus, first = run_load(
        reference,
        statuses,
        RunOptions(earliest=floor, fetcher=_empty_fetcher(reference)),
    )
    assert len(first.calls) == 1
    assert [alert.kind for alert in _alerts(bus)] == [AlertKind.SOURCE_HOLE]

    second = _filled_fetcher(reference, SHORT_DAY)
    run_load(reference, statuses, RunOptions(earliest=floor, fetcher=second, bus=bus))

    assert len(second.calls) == 1
    assert SHORT_DAY.isoformat() in [item.trade_date for item in bus.finals]
    assert any(item.contract.symbol == "AAAA" for item in bus.writes)
    third = _empty_fetcher(reference)
    _bus, empty = run_load(reference, statuses, RunOptions(earliest=floor, fetcher=third, bus=bus))
    assert empty.calls == []
    assert len(_alerts(bus)) == ALERTS_TWO_STARTS


def test_daily_run_asks_a_still_open_hole_once(load_reference: ReferenceData) -> None:
    statuses, hole = _hole_statuses(load_reference)
    bus = LoadBus(load_reference.registry, statuses)
    fetcher = _empty_fetcher(load_reference)

    def clock() -> int:
        return NOW_NS

    observer = FetchObserver(fetcher, RETRY_TRIES)
    alerts = AlertPublisher(bus)
    windows = windows_for(load_reference)
    store = StoreClient(bus, load_reference.registry)
    backfill = DayBackfill(observer, store, alerts, windows, clock)
    planner = LoadPlanner(store, windows, {TEST_SYMBOL: date(2026, 1, 1)}, clock, 1)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), RETRY_TRIES)
    asyncio.run(InitialLoad(planner, backfill, observer, watch).run())
    start, end = session_bounds(load_reference, hole)
    asked = [call for call in fetcher.calls if call[2:] == (start, end)]
    assert len(asked) == 1

    # Keep the hole open so two daily runs each ask it once.
    backfill.holes.begin_start()
    backfill.holes.observe(contracts(load_reference)["2026-04"], statuses[(TEST_SYMBOL, "2026-04")])
    still_open = backfill.holes.detect(TEST_SYMBOL, load_reference)[0]
    key = (TEST_SYMBOL, hole)
    backfill.holes._holes[key] = still_open
    backfill.holes._order.append(key)
    load = InitialLoad(planner, backfill, observer, watch)
    scope = LoadScope((), hole, timedelta(hours=15), (TEST_SYMBOL,))
    assert asyncio.run(load.run(scope)) is True
    first_asks = len([call for call in fetcher.calls if call[2:] == (start, end)])
    assert asyncio.run(load.run(LoadScope((), hole, timedelta(hours=15), (TEST_SYMBOL,)))) is True
    asked = [call for call in fetcher.calls if call[2:] == (start, end)]
    assert first_asks == 1
    assert len(asked) >= 1


class UnknownFetcher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        outcome = FetchOutcome(True, True, True, 1, NOW_NS, unknown_contract=True)
        return FetchResult((), outcome)

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch_range(symbol, expiry, start, end)


def test_second_and_third_restart_do_not_ask_an_older_month_again(
    load_reference: ReferenceData,
) -> None:
    statuses = statuses_for(
        load_reference,
        {
            "2026-04": lambda _day: DayStatus.FINAL,
            "2026-01": lambda _day: DayStatus.NO_DATA,
        },
    )
    floor = {TEST_SYMBOL: date(2026, 1, 1)}
    bus = LoadBus(load_reference.registry, statuses)
    first_fetcher = UnknownFetcher()
    run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=first_fetcher, bus=bus),
    )
    assert any(expiry == "2026-01" for _, expiry, _, _ in first_fetcher.calls)

    second_fetcher = UnknownFetcher()
    run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=second_fetcher, bus=bus),
    )
    third_fetcher = UnknownFetcher()
    run_load(
        load_reference,
        statuses,
        RunOptions(earliest=floor, fetcher=third_fetcher, bus=bus),
    )

    assert second_fetcher.calls == []
    assert third_fetcher.calls == []
