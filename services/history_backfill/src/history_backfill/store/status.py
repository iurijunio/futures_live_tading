from __future__ import annotations

from collections.abc import Iterable

from contracts.bar_store import StatusDay
from domain.bar_status import DayStatus, MinuteStatus

# Statuses the domain gives only when stored bars exist. IN_PROGRESS is not one of them: the domain
# assigns it from the clock before it looks at bars. Calendar statuses are left out for the same
# reason as before: they can stay unverified or unknown whatever is fetched.
DATA_STATUSES = frozenset({DayStatus.FINAL, DayStatus.FINAL_WITH_GAPS, DayStatus.PARTIAL, DayStatus.COMPLETE})


def day_holds_bars(day: StatusDay) -> bool:
    """True when the store holds bars for the day, whatever the calendar status says."""
    if day.status in DATA_STATUSES:
        return True
    return any(item.status is MinuteStatus.BAR and item.ranges for item in day.minutes)


def holds_bars(days: Iterable[StatusDay]) -> bool:
    return any(day_holds_bars(day) for day in days)
