from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from contracts.bar_store import StatusDay
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus, MinuteStatus
from domain.bars import NS_PER_MINUTE
from domain.calendar import CalendarStatus, HolidayTable, WeeklySchedule, expected_minutes
from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.store import day_holds_bars

MIN_BAR_DAYS = 2


@dataclass(frozen=True, slots=True)
class Hole:
    symbol: str
    trade_date: date
    contracts: tuple[Contract, ...]


@dataclass(slots=True)
class _Coverage:
    days: set[date] = field(default_factory=set)
    final_empty: set[date] = field(default_factory=set)
    counts: dict[tuple[str, str], dict[date, int]] = field(default_factory=dict)
    contracts: dict[tuple[str, str], Contract] = field(default_factory=dict)
    fetched: dict[tuple[str, str], dict[date, int]] = field(default_factory=dict)

    def record(self, contract: Contract, day: date, count: int) -> None:
        key = (contract.symbol, contract.expiry)
        self.contracts[key] = contract
        self.days.add(day)
        by_day = self.counts.setdefault(key, {})
        by_day[day] = max(by_day.get(day, 0), count)


class HoleTracker:
    """Symbol-wide bar coverage from the walk and the holes still waiting to be filled."""

    def __init__(self) -> None:
        self._coverage: dict[str, _Coverage] = {}
        self._holes: dict[tuple[str, date], Hole] = {}
        self._order: list[tuple[str, date]] = []
        self._detected: set[str] = set()

    def begin_start(self) -> None:
        self._coverage.clear()
        self._holes.clear()
        self._order.clear()
        self._detected.clear()

    def observe(self, contract: Contract, days: Sequence[StatusDay]) -> None:
        coverage = self._coverage.setdefault(contract.symbol, _Coverage())
        coverage.contracts[(contract.symbol, contract.expiry)] = contract
        for item in days:
            day = date.fromisoformat(item.trade_date)
            count = _bar_count(item)
            if count:
                coverage.record(contract, day, count)
            elif item.status in (DayStatus.FINAL_NO_DATA, DayStatus.UNKNOWN_CALENDAR):
                coverage.final_empty.add(day)

    def record(self, contract: Contract, day: date, count: int) -> None:
        """Keeps what a fetch answered for the short-day check; hole detection reads only the store."""
        coverage = self._coverage.setdefault(contract.symbol, _Coverage())
        key = (contract.symbol, contract.expiry)
        coverage.contracts[key] = contract
        coverage.fetched.setdefault(key, {})[day] = count

    def counts(self, symbol: str) -> Iterator[tuple[Contract, Mapping[date, int]]]:
        coverage = self._coverage.get(symbol)
        if coverage is None:
            return
        for key, contract in coverage.contracts.items():
            yield contract, _larger(coverage.counts.get(key, {}), coverage.fetched.get(key, {}))

    def detect(self, symbol: str, reference: ReferenceData) -> list[Hole]:
        if symbol in self._detected:
            return [self._holes[key] for key in self._order if key[0] == symbol]
        self._detected.add(symbol)
        coverage = self._coverage.get(symbol)
        if coverage is None:
            return []
        group = reference.registry.get(symbol).calendar_group
        other_group_days = {
            day
            for other_symbol, other in self._coverage.items()
            if other_symbol != symbol and reference.registry.get(other_symbol).calendar_group == group
            for day in other.days
        }
        holes = _symbol_holes(symbol, coverage, reference, other_group_days)
        for hole in holes:
            key = (symbol, hole.trade_date)
            self._holes[key] = hole
            self._order.append(key)
            log_event(
                "hole_found",
                symbol=symbol,
                trade_date=hole.trade_date.isoformat(),
                expiries=[contract.expiry for contract in hole.contracts],
            )
        return holes

    def active(self) -> tuple[Hole, ...]:
        return tuple(self._holes[key] for key in self._order if key in self._holes)

    def claim(self, hole: Hole, contract: Contract) -> None:
        key = (hole.symbol, hole.trade_date)
        if key not in self._holes:
            return
        del self._holes[key]
        self._order.remove(key)
        log_event(
            "hole_filled",
            symbol=hole.symbol,
            trade_date=hole.trade_date.isoformat(),
            expiry=contract.expiry,
        )


def _larger(stored: Mapping[date, int], fetched: Mapping[date, int]) -> dict[date, int]:
    """Bars are never removed from the store, so the larger count of a day is the true one."""
    return {day: max(stored.get(day, 0), fetched.get(day, 0)) for day in stored.keys() | fetched.keys()}


def ranges_text(days: Sequence[date]) -> str:
    """Hole dates grouped into inclusive date ranges for the alert detail."""
    ordered = sorted(days)
    if not ordered:
        return ""
    ranges: list[str] = []
    start = previous = ordered[0]
    for day in ordered[1:]:
        if day == previous + timedelta(days=1):
            previous = day
            continue
        ranges.append(_range_text(start, previous))
        start = previous = day
    ranges.append(_range_text(start, previous))
    return ", ".join(ranges)


def _range_text(start: date, end: date) -> str:
    if start == end:
        return start.isoformat()
    return f"{start.isoformat()}..{end.isoformat()}"


def _symbol_holes(
    symbol: str,
    coverage: _Coverage,
    reference: ReferenceData,
    other_group_days: set[date],
) -> list[Hole]:
    ordered = sorted(coverage.days)
    if len(ordered) < MIN_BAR_DAYS:
        return []
    instrument = reference.registry.get(symbol)
    group = instrument.calendar_group
    schedule = reference.calendar_groups[group]
    holidays = reference.holidays[group]
    result: list[Hole] = []
    current = ordered[0] + timedelta(days=1)
    last = ordered[-1]
    while current < last:
        if (
            current in coverage.final_empty
            and current not in coverage.days
            and _is_candidate_session(current, schedule, holidays, other_group_days)
        ):
            targets = _targets(coverage, ordered, current)
            if targets:
                result.append(Hole(symbol, current, targets))
        current += timedelta(days=1)
    return result


def _is_candidate_session(
    day: date,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    other_group_days: set[date],
) -> bool:
    kind = holidays.day_kind(day)
    if kind is CalendarStatus.HOLIDAY_CLOSED:
        return False
    if kind is CalendarStatus.EARLY_CLOSE:
        return day in other_group_days
    return bool(expected_minutes(day, schedule))


def _targets(coverage: _Coverage, ordered: list[date], day: date) -> tuple[Contract, ...]:
    position = bisect_left(ordered, day)
    if position == 0 or position >= len(ordered):
        return ()
    before, after = ordered[position - 1], ordered[position]
    best = 0
    selected: list[tuple[str, str]] = []
    for key, counts in coverage.counts.items():
        earlier, later = counts.get(before, 0), counts.get(after, 0)
        if earlier <= 0 or later <= 0:
            continue
        score = earlier + later
        if score > best:
            best, selected = score, [key]
        elif score == best:
            selected.append(key)
    return tuple(coverage.contracts[key] for key in sorted(selected))


def _bar_count(item: StatusDay) -> int:
    if not day_holds_bars(item):
        return 0
    count = sum(
        (interval.end - interval.start) // NS_PER_MINUTE
        for group in item.minutes
        if group.status is MinuteStatus.BAR
        for interval in group.ranges
    )
    return count or 1
