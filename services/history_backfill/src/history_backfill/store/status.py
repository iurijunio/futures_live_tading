from __future__ import annotations

from collections.abc import Iterable

from contracts.bar_store import StatusDay
from domain.bar_status import DayStatus

# Statuses that mean the store already holds bars. Calendar statuses are left out on purpose:
# they can stay unverified or unknown whatever is fetched, so they never prove that data exists.
DATA_STATUSES = frozenset({DayStatus.FINAL, DayStatus.FINAL_WITH_GAPS, DayStatus.IN_PROGRESS})


def holds_bars(days: Iterable[StatusDay]) -> bool:
    return any(day.status in DATA_STATUSES for day in days)
