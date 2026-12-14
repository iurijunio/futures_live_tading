from __future__ import annotations

from collections.abc import Iterable

from contracts.bar_store import StatusDay
from domain.bar_status import DayStatus

# Statuses the domain gives only when stored bars exist. IN_PROGRESS is not one of them: the domain
# assigns it from the clock before it looks at bars. Calendar statuses are left out for the same
# reason as before: they can stay unverified or unknown whatever is fetched.
DATA_STATUSES = frozenset({DayStatus.FINAL, DayStatus.FINAL_WITH_GAPS, DayStatus.PARTIAL, DayStatus.COMPLETE})


def holds_bars(days: Iterable[StatusDay]) -> bool:
    return any(day.status in DATA_STATUSES for day in days)
