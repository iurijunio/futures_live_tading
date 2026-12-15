from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from domain.bar_quality import bar_datetime
from domain.bars import to_ns
from domain.calendar import session_close
from domain.expiry import Contract, generate_contracts

from history_backfill.config import ScheduleConfig
from history_backfill.windows import ContractWindow

LOOKAHEAD_DAYS = 8  # a full week, so a weekend does not hide the next session
LISTING_YEARS_AHEAD = 2  # years past the day in which a contract can still be listed or trade


class RunKind(StrEnum):
    AFTER_CLOSE = "after_close"
    SECOND = "second"


@dataclass(frozen=True, slots=True)
class RunDue:
    at: int
    kind: RunKind
    trade_date: date
    group: str
    contracts: tuple[Contract, ...]


class DailyPlanner:
    """Turns each group's session close and the configured delays into due runs."""

    def __init__(self, windows: ContractWindow, config: ScheduleConfig) -> None:
        self.windows = windows
        self.reference = windows.reference
        self.config = config

    def next_due(self, after: int) -> tuple[RunDue, ...]:
        candidates = [
            (at, kind, day, group)
            for group in self.reference.calendar_groups
            for day in self._days(group, after)
            for at, kind in self._times(day, group, after)
        ]
        if not candidates:
            return ()
        earliest = min(item[0] for item in candidates)
        tied = sorted(
            (item for item in candidates if item[0] == earliest),
            key=lambda item: (item[3], item[1], item[2]),
        )
        return tuple(
            RunDue(at, kind, day, group, self._contracts(group, day)) for at, kind, day, group in tied
        )

    def _days(self, group: str, after: int) -> Iterator[date]:
        now = bar_datetime(after)
        margin = max(self.config.after_close_delay, self.config.second_delay)
        day = (now - margin).date() - timedelta(days=1)
        last = (now + margin).date() + timedelta(days=LOOKAHEAD_DAYS)
        while day <= last:
            yield day
            day += timedelta(days=1)

    def _times(self, day: date, group: str, after: int) -> tuple[tuple[int, RunKind], ...]:
        schedule = self.reference.calendar_groups[group]
        close = session_close(day, schedule, self.reference.holidays[group])
        if close is None:
            return ()
        delays = (
            (RunKind.AFTER_CLOSE, self.config.after_close_delay),
            (RunKind.SECOND, self.config.second_delay),
        )
        return tuple((at, kind) for kind, delay in delays if (at := to_ns(close + delay)) > after)

    def _contracts(self, group: str, day: date) -> tuple[Contract, ...]:
        schedule = self.reference.calendar_groups[group]
        holidays = self.reference.holidays[group]
        if session_close(day, schedule, holidays) is None:
            return ()
        contracts: list[Contract] = []
        for symbol in self.reference.registry.symbols():
            if self.reference.registry.get(symbol).calendar_group == group:
                contracts.extend(self._alive(symbol, day))
        return tuple(sorted(contracts, key=lambda item: item.expiry))

    def _alive(self, symbol: str, day: date) -> Iterator[Contract]:
        """Listed contracts not expired on the day, plus the nearest one not listed yet.

        The next contract can trade before the registry lists it (its previous expiry has not
        passed), so it is updated too; the source answers for it, and an unknown answer is final.
        """
        instrument = self.reference.registry.get(symbol)
        calendar = self.windows.calendar(symbol)
        contracts = generate_contracts(instrument, calendar, day.year - 1, day.year + LISTING_YEARS_AHEAD)
        upcoming: list[Contract] = []
        for contract in contracts:
            if contract.active_from.date() <= day <= contract.last_minute.date():
                yield contract
            elif contract.active_from.date() > day:
                upcoming.append(contract)
        if upcoming:
            yield min(upcoming, key=lambda item: item.active_from)
