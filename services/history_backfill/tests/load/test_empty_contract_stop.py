from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from backfill_support import NS_PER_MINUTE, TEST_SYMBOL, bar, make_market, reference_from, session_bounds
from bridge_client import FakeConfig
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import CalendarStatus
from domain.expiry import Contract, shift_month
from domain_bus import (
    calendar_of,
    contract_for,
    requested_expiries,
    run_domain_load,
    trading_days,
)

NOW_NS = to_ns(
    datetime(2026, 4, 10, 12, tzinfo=UTC)
)  # before the next listed contract, which has no bars here
OLD_NOW_NS = to_ns(datetime(2018, 12, 14, 12, tzinfo=UTC))
FLOOR = {TEST_SYMBOL: date(2024, 1, 1)}
OLD_FLOOR = {TEST_SYMBOL: date(2016, 1, 1)}
DATA_EXPIRIES = ("2026-04", "2026-01")
EMPTY_EXPIRY = "2025-04"
OLDER_EXPIRY = "2025-01"


def _session_bars(reference: ReferenceData, day: date) -> tuple:
    start, end = session_bounds(reference, day)
    return tuple(bar(ts) for ts in range(start, end, NS_PER_MINUTE))


def _data_day(reference: ReferenceData, contract: Contract) -> date:
    """A trading day two months before the expiry month: inside one cycle of the expiry, as real bars are."""
    year, month = shift_month(int(contract.expiry[:4]), int(contract.expiry[5:7]), -2)
    day = date(year, month, 1)
    return next(item for item in trading_days(reference, contract) if item >= day)


def _unverified_market(tmp_path: Path) -> Path:
    # Same instrument with the expiry time unchecked, as MES and MGC are: each last day stays unverified.
    market = make_market(tmp_path / "market", months=(1, 4))
    path = market / "instruments.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("expiry_time_checked = true", "expiry_time_checked = false"), encoding="utf-8"
    )
    return market


def test_unverified_last_day_does_not_keep_an_empty_contract_walking(tmp_path: Path) -> None:
    market = _unverified_market(tmp_path)
    reference = reference_from(market)
    history = {}
    for expiry in DATA_EXPIRIES:
        contract = contract_for(reference, TEST_SYMBOL, expiry)
        history[(TEST_SYMBOL, expiry)] = _session_bars(reference, _data_day(reference, contract))

    bus, bridge = run_domain_load(market, reference, NOW_NS, FakeConfig(history=history), FLOOR)

    assert {*DATA_EXPIRIES, EMPTY_EXPIRY, OLDER_EXPIRY} <= set(requested_expiries(bridge))
    assert "2024-04" not in requested_expiries(bridge)
    empty = contract_for(reference, TEST_SYMBOL, EMPTY_EXPIRY)
    days = trading_days(reference, empty)
    assert bus.status_of(TEST_SYMBOL, EMPTY_EXPIRY, days[-1]) is DayStatus.UNVERIFIED_CALENDAR
    # Good Friday 2025 is the expiry day: a closed day that the unverified last-day rule still leaves pending.
    expiry_day = empty.last_minute.date()
    _, holidays = calendar_of(reference, TEST_SYMBOL)
    assert holidays.day_kind(expiry_day) is CalendarStatus.HOLIDAY_CLOSED
    assert bus.status_of(TEST_SYMBOL, EMPTY_EXPIRY, expiry_day) is DayStatus.UNVERIFIED_CALENDAR
    inside_floor = [day for day in days if day >= FLOOR[TEST_SYMBOL]]
    assert (
        bus.status_of(TEST_SYMBOL, EMPTY_EXPIRY, inside_floor[len(inside_floor) // 2])
        is DayStatus.FINAL_NO_DATA
    )


def test_empty_contract_in_a_year_without_holiday_calendar_stops_the_load(tmp_path: Path) -> None:
    market = make_market(tmp_path / "market", months=(1, 4))
    reference = reference_from(market)
    # 2019-01 and 2018-04 are both listed on 2018-12-14 (the previous listed month of 2019-01 is 2018-04),
    # so both have data; 2018-01 is the first contract the source has no bars for.
    data_expiries = ("2019-01", "2018-04")
    history = {}
    for expiry in data_expiries:
        data_contract = contract_for(reference, TEST_SYMBOL, expiry)
        history[(TEST_SYMBOL, expiry)] = _session_bars(reference, _data_day(reference, data_contract))
    config = FakeConfig(history=history)

    bus, bridge = run_domain_load(market, reference, OLD_NOW_NS, config, OLD_FLOOR)

    requested = requested_expiries(bridge)
    assert {*data_expiries, "2018-01", "2017-04"} <= set(requested)
    assert "2017-01" not in requested
    empty = contract_for(reference, TEST_SYMBOL, "2018-01")
    assert {bus.status_of(TEST_SYMBOL, "2018-01", day) for day in trading_days(reference, empty)} == {
        DayStatus.UNKNOWN_CALENDAR
    }
