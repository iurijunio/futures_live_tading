from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest
from domain.calendar import HolidayKind, HolidayRow, HolidayTable, WeeklySchedule
from domain.expiry import (
    ExpiryCalendar,
    UnknownExpiryRuleError,
    expiry_date,
    generate_contracts,
)
from domain.registry import CheckThresholds, Instrument

SOURCE = "https://www.cmegroup.com/tools-information/holiday-calendar.html"
THANKSGIVING = date(2026, 11, 26)


@pytest.fixture
def calendar() -> ExpiryCalendar:
    schedule = WeeklySchedule(
        timezone="America/New_York",
        open_weekdays=(6, 0, 1, 2, 3),
        close_weekdays=(0, 1, 2, 3, 4),
        open_time=time(18, 0),
        close_time=time(17, 0),
        break_start=time(17, 0),
        break_end=time(18, 0),
        market_wide_gap_minutes=15,
    )
    holidays = HolidayTable(
        group="equity_index",
        complete_years=frozenset({2026}),
        rows={THANKSGIVING: HolidayRow(THANKSGIVING, HolidayKind.HOLIDAY_CLOSED, SOURCE)},
    )
    return ExpiryCalendar(schedule, holidays)


def make_instrument(rule: str, checked: bool, months: tuple[int, ...], expiry_time: time) -> Instrument:
    return Instrument(
        symbol="TEST",
        tick_size=Decimal("0.25"),
        point_value=Decimal("2"),
        calendar_group="equity_index",
        listed_months=months,
        expiry_rule=rule,
        expiry_time=expiry_time,
        expiry_time_checked=checked,
        checks=CheckThresholds(10, 60, 10, 20, 5, Decimal("0.05")),
    )


def test_third_friday_contract_has_session_minutes(
    calendar: ExpiryCalendar,
) -> None:
    instrument = make_instrument("third_friday", True, (9,), time(9, 30))

    assert expiry_date("third_friday", 2026, 9, calendar) == date(2026, 9, 18)
    contract = generate_contracts(instrument, calendar, 2026, 2026)[0]

    assert contract.expiry == "2026-09"
    assert contract.active_from == datetime(2025, 9, 19, 13, 29, tzinfo=UTC)
    assert contract.last_minute == datetime(2026, 9, 18, 13, 29, tzinfo=UTC)


def test_third_last_business_day_skips_a_closed_holiday(
    calendar: ExpiryCalendar,
) -> None:
    instrument = make_instrument("third_last_business_day", True, (11,), time(17, 0))

    assert expiry_date("third_last_business_day", 2026, 11, calendar) == date(2026, 11, 25)
    contract = generate_contracts(instrument, calendar, 2026, 2026)[0]

    assert contract.active_from == datetime(2025, 11, 26, 21, 59, tzinfo=UTC)
    assert contract.last_minute == datetime(2026, 11, 25, 21, 59, tzinfo=UTC)


def test_unchecked_expiry_time_and_unknown_year_mark_last_day_unverified(
    calendar: ExpiryCalendar,
) -> None:
    checked = make_instrument("third_friday", True, (9,), time(9, 30))
    unchecked = make_instrument("third_friday", False, (9,), time(9, 30))

    assert generate_contracts(checked, calendar, 2026, 2026)[0].last_day_verified is True
    assert generate_contracts(unchecked, calendar, 2026, 2026)[0].last_day_verified is False
    assert generate_contracts(checked, calendar, 2027, 2027)[0].last_day_verified is False


def test_unknown_rule_is_rejected(calendar: ExpiryCalendar) -> None:
    with pytest.raises(UnknownExpiryRuleError, match="unknown expiry rule"):
        expiry_date("last_friday", 2026, 9, calendar)
