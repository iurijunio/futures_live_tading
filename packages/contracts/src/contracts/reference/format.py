from collections.abc import Mapping
from dataclasses import dataclass

from domain.calendar import HolidayTable, WeeklySchedule
from domain.registry import Registry

SCHEMA_VERSION = 1
REFERENCE_DIR = "config/market"
INSTRUMENTS_FILE = "instruments.toml"
GROUPS_FILE = "calendar_groups.toml"
HOLIDAY_FOLDER = "holidays"


def holiday_file(group: str) -> str:
    return f"{REFERENCE_DIR}/{HOLIDAY_FOLDER}/{group}.toml"


@dataclass(frozen=True, slots=True)
class ReferenceData:
    registry: Registry
    calendar_groups: Mapping[str, WeeklySchedule]
    holidays: Mapping[str, HolidayTable]
