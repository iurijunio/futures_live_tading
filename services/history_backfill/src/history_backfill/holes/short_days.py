from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from contracts.reference import ReferenceData
from domain.calendar import CalendarStatus, WeeklySchedule, expected_minutes
from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.day.backfill import DayBackfill
from history_backfill.holes.state import ranges_text

NEIGHBOUR_DAYS = 7  # a full week: a longer quiet stretch is thin trading, not a short answer


@dataclass(frozen=True, slots=True)
class ShortDayRule:
    """A day is short with fewer than `ratio` of its normal neighbours' bars; it is asked `tries` times."""

    ratio: float
    tries: int


@dataclass(frozen=True, slots=True)
class ShortDay:
    contract: Contract
    trade_date: date
    bars: int
    enough: float  # bars that make the day whole again
    normal: bool  # False on an early close, where few bars are usually right


def find_short_days(
    contract: Contract, counts: Mapping[date, int], reference: ReferenceData, ratio: float
) -> list[ShortDay]:
    """Days far below the normal, well-traded days around them.

    An early close can be found short but never serves as a neighbour.
    """
    group = reference.registry.get(contract.symbol).calendar_group
    schedule, holidays = reference.calendar_groups[group], reference.holidays[group]
    full = [
        day
        for day in sorted(counts)
        if holidays.day_kind(day) is CalendarStatus.NORMAL
        and counts[day] >= ratio * _session_minutes(day, schedule)
    ]
    result: list[ShortDay] = []
    for before, after in pairwise(full):
        if (after - before).days > NEIGHBOUR_DAYS:
            continue
        enough = ratio * min(counts[before], counts[after])
        for offset in range(1, (after - before).days):
            day = before + timedelta(days=offset)
            kind = holidays.day_kind(day)
            bars = counts.get(day, 0)
            if kind is CalendarStatus.HOLIDAY_CLOSED or not expected_minutes(day, schedule) or bars >= enough:
                continue
            result.append(ShortDay(contract, day, bars, enough, kind is CalendarStatus.NORMAL))
    return result


class ShortDayRetry:
    """Asks short days again, once per run: the data source answers from servers that do not match."""

    def __init__(self, rule: ShortDayRule) -> None:
        self.rule = rule
        self._tries: dict[tuple[Contract, date], int] = {}
        self._asked: set[tuple[Contract, date]] = set()

    def begin_run(self) -> None:
        self._asked.clear()

    async def ask(self, symbol: str, backfill: DayBackfill, stopped: Callable[[], bool]) -> str | None:
        """Returns the alert text for normal days that used their last try in this run."""
        given_up: dict[str, list[date]] = {}
        for day in self._due(symbol, backfill):
            if await self._ask_day(day, backfill) and day.normal:
                given_up.setdefault(day.contract.expiry, []).append(day.trade_date)
            if stopped():
                break
        if not given_up:
            return None
        days = "; ".join(f"{expiry}: {ranges_text(dates)}" for expiry, dates in sorted(given_up.items()))
        return f"days still short for {symbol} after {self.rule.tries} tries: {days}"

    def _due(self, symbol: str, backfill: DayBackfill) -> list[ShortDay]:
        holes = {hole.trade_date for hole in backfill.holes.active() if hole.symbol == symbol}
        return [
            day
            for contract, counts in backfill.holes.counts(symbol)
            for day in find_short_days(contract, counts, backfill.windows.reference, self.rule.ratio)
            if day.trade_date not in holes
            and (contract, day.trade_date) not in self._asked
            and self._tries.get((contract, day.trade_date), 0) < self.rule.tries
        ]

    async def _ask_day(self, day: ShortDay, backfill: DayBackfill) -> bool:
        """True when the day is still short and this was its last try."""
        key = (day.contract, day.trade_date)
        self._asked.add(key)
        result = await backfill.retry_hole(day.contract, day.trade_date, above=day.bars, whole=day.enough)
        if not result.answered:
            return False  # a failed request says nothing about the day
        self._tries[key] = self._tries.get(key, 0) + 1
        if result.error is None:
            backfill.holes.record(day.contract, day.trade_date, result.bars)
        short = result.error is not None or result.bars < day.enough
        log_event(
            "short_day_asked" if short else "short_day_filled",
            contract={"symbol": day.contract.symbol, "expiry": day.contract.expiry},
            trade_date=day.trade_date.isoformat(),
            bars_before=day.bars,
            bars=result.bars,
            tries=self._tries[key],
        )
        return short and self._tries[key] >= self.rule.tries


def _session_minutes(day: date, schedule: WeeklySchedule) -> int:
    return sum(int((item.end - item.start).total_seconds()) // 60 for item in expected_minutes(day, schedule))
