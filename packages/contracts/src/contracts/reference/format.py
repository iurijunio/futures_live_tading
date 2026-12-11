from collections.abc import Mapping
from dataclasses import dataclass

from domain.calendar import HolidayTable, WeeklySchedule
from domain.registry import Registry

SCHEMA_VERSION = 1
INSTRUMENTS_FILE = "instruments.toml"
GROUPS_FILE = "calendar_groups.toml"
HOLIDAY_FOLDER = "holidays"


@dataclass(frozen=True, slots=True)
class ReferenceData:
    registry: Registry
    calendar_groups: Mapping[str, WeeklySchedule]
    holidays: Mapping[str, HolidayTable]
