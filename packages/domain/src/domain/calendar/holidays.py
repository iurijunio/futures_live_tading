from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class CalendarStatus(StrEnum):
    NORMAL = "normal"
    HOLIDAY_CLOSED = "holiday_closed"
    EARLY_CLOSE = "early_close"
    UNKNOWN = "unknown_calendar"


class HolidayKind(StrEnum):
    HOLIDAY_CLOSED = "holiday_closed"
    EARLY_CLOSE = "early_close"


@dataclass(frozen=True, slots=True)
class HolidayRow:
    date: date
    kind: HolidayKind
    source: str


@dataclass(frozen=True, slots=True)
class HolidayTable:
    group: str
    complete_years: frozenset[int]
    rows: Mapping[date, HolidayRow]

    def is_complete(self, year: int) -> bool:
        return year in self.complete_years

    def row_for(self, day: date) -> HolidayRow | None:
        return self.rows.get(day)

    def day_kind(self, day: date) -> CalendarStatus:
        if not self.is_complete(day.year):
            return CalendarStatus.UNKNOWN
        row = self.row_for(day)
        return CalendarStatus(row.kind.value) if row is not None else CalendarStatus.NORMAL

    def irregular_reason(self, day: date) -> str | None:
        kind = self.day_kind(day)
        if kind in (CalendarStatus.HOLIDAY_CLOSED, CalendarStatus.EARLY_CLOSE):
            return kind.value
        return None
