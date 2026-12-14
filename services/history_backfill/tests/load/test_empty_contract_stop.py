from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from backfill_support import NS_PER_MINUTE, TEST_SYMBOL, bar, make_market, reference_from, session_bounds
from bridge_client import FakeConfig
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import CalendarStatus
from domain.expiry import Contract
from domain_bus import (
    calendar_of,
    contract_for,
    requested_expiries,
    run_domain_load,
    trading_days,
)

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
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
    # A day in the middle of the contract's life: its first session can fall before the listing.
    days = trading_days(reference, contract)
    return days[len(days) // 2]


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

    assert set(requested_expiries(bridge)) == {*DATA_EXPIRIES, EMPTY_EXPIRY}
    assert OLDER_EXPIRY not in requested_expiries(bridge)
    empty = contract_for(reference, TEST_SYMBOL, EMPTY_EXPIRY)
    days = trading_days(reference, empty)
    assert bus.status_of(TEST_SYMBOL, EMPTY_EXPIRY, days[-1]) is DayStatus.UNVERIFIED_CALENDAR
    # Good Friday 2025 is the expiry day: a closed day that the unverified last-day rule still leaves pending.
    expiry_day = empty.last_minute.date()
    _, holidays = calendar_of(reference, TEST_SYMBOL)
    assert holidays.day_kind(expiry_day) is CalendarStatus.HOLIDAY_CLOSED
    assert bus.status_of(TEST_SYMBOL, EMPTY_EXPIRY, expiry_day) is DayStatus.UNVERIFIED_CALENDAR
    assert bus.status_of(TEST_SYMBOL, EMPTY_EXPIRY, days[len(days) // 2]) is DayStatus.FINAL_NO_DATA


def test_empty_contract_in_a_year_without_holiday_calendar_stops_the_load(tmp_path: Path) -> None:
    market = make_market(tmp_path / "market", months=(1, 4))
    reference = reference_from(market)
    data_contract = contract_for(reference, TEST_SYMBOL, "2018-04")
    config = FakeConfig(
        history={(TEST_SYMBOL, "2018-04"): _session_bars(reference, _data_day(reference, data_contract))}
    )

    bus, bridge = run_domain_load(market, reference, OLD_NOW_NS, config, OLD_FLOOR)

    requested = requested_expiries(bridge)
    assert set(requested) == {"2018-04", "2018-01"}
    empty = contract_for(reference, TEST_SYMBOL, "2018-01")
    assert {bus.status_of(TEST_SYMBOL, "2018-01", day) for day in trading_days(reference, empty)} == {
        DayStatus.UNKNOWN_CALENDAR
    }
