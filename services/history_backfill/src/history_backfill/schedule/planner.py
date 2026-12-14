from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bars import to_ns
from domain.calendar import session_close
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from domain.registry import Instrument

from history_backfill.config import ScheduleConfig

CONTRACT_YEARS_BACK = 2
CONTRACT_YEARS_FORWARD = 1
LOOKAHEAD_DAYS = 8  # a full week, so a weekend does not hide the next session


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

    def __init__(self, reference: ReferenceData, config: ScheduleConfig) -> None:
        self.reference = reference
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
        calendar = ExpiryCalendar(schedule, holidays)
        contracts: list[Contract] = []
        for symbol in self.reference.registry.symbols():
            instrument = self.reference.registry.get(symbol)
            if instrument.calendar_group == group:
                contracts.extend(self._alive(instrument, calendar, day))
        return tuple(sorted(contracts, key=lambda item: item.expiry))

    def _alive(self, instrument: Instrument, calendar: ExpiryCalendar, day: date) -> Iterator[Contract]:
        first = day.year - CONTRACT_YEARS_BACK
        for contract in generate_contracts(instrument, calendar, first, day.year + CONTRACT_YEARS_FORWARD):
            if contract.first_minute.date() <= day <= contract.last_minute.date():
                yield contract
