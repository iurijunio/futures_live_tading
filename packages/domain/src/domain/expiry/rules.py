from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from domain.calendar import HolidayKind, WeeklySchedule, expected_minutes
from domain.calendar.holidays import HolidayTable
from domain.registry import Instrument

FRIDAY = 4
THIRD = 3


class UnknownExpiryRuleError(KeyError):
    def __init__(self, rule: str) -> None:
        self.rule = rule
        super().__init__(f"unknown expiry rule: {rule}")


class ImpossibleExpiryError(ValueError):
    def __init__(self, year: int, month: int) -> None:
        super().__init__(f"fewer than three business days in {year:04d}-{month:02d}")


@dataclass(frozen=True, slots=True)
class ExpiryCalendar:
    schedule: WeeklySchedule
    holidays: HolidayTable

    def is_business_day(self, day: date) -> bool:
        if day.weekday() not in self.schedule.close_weekdays:
            return False
        row = self.holidays.row_for(day)
        return row is None or row.kind is not HolidayKind.HOLIDAY_CLOSED


@dataclass(frozen=True, slots=True)
class Contract:
    symbol: str
    expiry: str
    first_minute: datetime
    last_minute: datetime
    last_day_verified: bool


def third_friday(year: int, month: int, calendar: ExpiryCalendar) -> date:
    first = date(year, month, 1)
    offset = (FRIDAY - first.weekday()) % 7
    return first + timedelta(days=offset + 14)


def third_last_business_day(year: int, month: int, calendar: ExpiryCalendar) -> date:
    day = date(year, month, monthrange(year, month)[1])
    found = 0
    while day.month == month:
        if calendar.is_business_day(day):
            found += 1
            if found == THIRD:
                return day
        day -= timedelta(days=1)
    raise ImpossibleExpiryError(year, month)


RULES = {
    "third_friday": third_friday,
    "third_last_business_day": third_last_business_day,
}


def expiry_date(rule: str, year: int, month: int, calendar: ExpiryCalendar) -> date:
    try:
        function = RULES[rule]
    except KeyError as exc:
        raise UnknownExpiryRuleError(rule) from exc
    return function(year, month, calendar)


def generate_contracts(
    instrument: Instrument,
    calendar: ExpiryCalendar,
    first_year: int,
    last_year: int,
) -> tuple[Contract, ...]:
    contracts = [
        _make_contract(instrument, calendar, year, month)
        for year in range(first_year, last_year + 1)
        for month in instrument.listed_months
    ]
    return tuple(contracts)


def _make_contract(
    instrument: Instrument,
    calendar: ExpiryCalendar,
    year: int,
    month: int,
) -> Contract:
    first_day = _first_business_day(year, month, calendar)
    first_minute = expected_minutes(first_day, calendar.schedule)[0].start
    last_day = expiry_date(instrument.expiry_rule, year, month, calendar)
    last_minute = _last_minute(last_day, instrument.expiry_time, calendar.schedule)
    verified = instrument.expiry_time_checked and calendar.holidays.is_complete(last_day.year)
    return Contract(
        symbol=instrument.symbol,
        expiry=f"{year:04d}-{month:02d}",
        first_minute=first_minute,
        last_minute=last_minute,
        last_day_verified=verified,
    )


def _first_business_day(year: int, month: int, calendar: ExpiryCalendar) -> date:
    day = date(year, month, 1)
    while not calendar.is_business_day(day):
        day += timedelta(days=1)
    return day


def _last_minute(day: date, expiry_time: time, schedule: WeeklySchedule) -> datetime:
    local = datetime.combine(day, expiry_time, tzinfo=schedule.zone)
    return (local - timedelta(minutes=1)).astimezone(UTC)
