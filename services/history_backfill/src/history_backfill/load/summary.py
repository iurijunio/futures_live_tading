from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from contracts.bar_store import StatusDay
from domain.bar_status import MinuteStatus
from domain.bars import NS_PER_MINUTE

from history_backfill.load.planner import NON_TRADING_STATUSES
from history_backfill.store import day_holds_bars


@dataclass(frozen=True, slots=True)
class ContractSummary:
    days_with_bars: int
    bars: int
    first_day: date | None
    last_day: date | None
    days_not_final: int


def summarize(days: Sequence[StatusDay]) -> ContractSummary:
    """Counts a contract's days and bars from the store's own status replies."""
    with_bars = [day for day in days if day_holds_bars(day)]
    dates = sorted(date.fromisoformat(day.trade_date) for day in with_bars)
    return ContractSummary(
        days_with_bars=len(with_bars),
        bars=sum(_bars(day) for day in with_bars),
        first_day=dates[0] if dates else None,
        last_day=dates[-1] if dates else None,
        days_not_final=sum(1 for day in days if not day.final and day.status not in NON_TRADING_STATUSES),
    )


def _bars(day: StatusDay) -> int:
    return sum(
        (item.end - item.start) // NS_PER_MINUTE
        for group in day.minutes
        if group.status is MinuteStatus.BAR
        for item in group.ranges
    )
