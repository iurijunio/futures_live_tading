from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from datetime import date, timedelta
from enum import StrEnum

from contracts.bar_store import (
    SCHEMA_VERSION,
    ContractKey,
    StatusDay,
    StatusReport,
)
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import CalendarStatus, expected_minutes, session_close, trading_day
from domain.expiry import Contract, generate_contracts, shift_month

from history_backfill.store import StoreClient, day_holds_bars
from history_backfill.windows import ContractWindow

NON_TRADING_STATUSES = frozenset({DayStatus.CLOSED, DayStatus.EXPIRED})
OPEN_STATUSES = frozenset({DayStatus.IN_PROGRESS})


class DayClass(StrEnum):
    DATA = "data"  # final, and the store holds bars
    EMPTY = "empty"  # final with no bars: nothing to ask again
    PENDING = "pending"  # not final yet: fetch it again, whether or not it holds bars
    SKIP = "skip"  # not a trading day yet or a closed day


def classify(day: StatusDay) -> DayClass:
    if day.status in NON_TRADING_STATUSES or day.status in OPEN_STATUSES:
        return DayClass.SKIP
    if day.final and day_holds_bars(day):
        return DayClass.DATA
    if day.final or day.status is DayStatus.FINAL_NO_DATA:
        return DayClass.EMPTY
    return DayClass.PENDING


def holds_data(day: StatusDay) -> bool:
    """True when the store holds bars for the day, final or not: the walk must not stop on them."""
    return day_holds_bars(day)


class LoadPlanner:
    """Selects contracts, request ranges and pending days from the registry and `bar_store.status`.

    A contract is walked backwards one range of `request_months` at a time, from its expiry (or
    today while it is open) until a whole expiry cycle of ranges has no bars. The data source sets
    the start: nothing here assumes one.
    """

    def __init__(
        self,
        store: StoreClient,
        windows: ContractWindow,
        earliest: Mapping[str, date],
        clock: Callable[[], int],
        request_months: int,
    ) -> None:
        self.store = store
        self.windows = windows
        self.earliest = earliest
        self.clock = clock
        self.request_months = request_months

    def today(self) -> date:
        return bar_datetime(self.clock()).date()

    def symbols(self) -> tuple[str, ...]:
        return self.windows.reference.registry.symbols()

    def contracts(self, symbol: str) -> Iterator[Contract]:
        """Listed contracts (from their previous expiry), newest first, year by year down to the floor."""
        today = self.today()
        floor = self.earliest.get(symbol)
        lowest = floor.year if floor is not None else date.min.year
        for year in range(today.year + 1, lowest - 1, -1):
            for contract in sorted(self._generated(symbol, year, year), key=_expiry, reverse=True):
                if contract.active_from.date() > today or self._below_floor(contract):
                    continue
                yield contract

    def forward(self, symbol: str) -> Iterator[Contract]:
        """Contracts the registry does not list yet, nearest first; the source decides if they trade."""
        today = self.today()
        for contract in self.windows.contracts_from(symbol, today):
            if contract.active_from.date() > today:
                yield contract

    def empty_limit(self, symbol: str) -> int:
        """Empty ranges in a row that end the walk: one whole expiry cycle, in ranges."""
        cycle = self.windows.cycle_months(symbol)
        return max(1, -(-cycle // self.request_months))

    def ranges(self, contract: Contract) -> Iterator[tuple[date, date]]:
        """Trade-date ranges of the contract, newest first, each `request_months` long."""
        last = min(contract.last_minute.date(), self.today())
        floor = self.earliest.get(contract.symbol)
        end = last
        while True:
            year, month = shift_month(end.year, end.month, -(self.request_months - 1))
            first = date(year, month, 1)
            if floor is not None and first < floor:
                first = min(floor, end)
            yield first, end
            if floor is not None and first <= floor:
                return
            end = first - timedelta(days=1)

    def ready(self, symbol: str, day: date, delay: timedelta) -> bool:
        """True when the session's update delay has passed at the clock's time."""
        reference = self.windows.reference
        group = reference.registry.get(symbol).calendar_group
        close = session_close(day, reference.calendar_groups[group], reference.holidays[group])
        return close is None or self.clock() >= to_ns(close + delay)

    def has_session(self, symbol: str, day: date) -> bool:
        reference = self.windows.reference
        group = reference.registry.get(symbol).calendar_group
        holidays = reference.holidays[group]
        if holidays.day_kind(day) is CalendarStatus.HOLIDAY_CLOSED:
            return False
        return bool(expected_minutes(day, reference.calendar_groups[group]))

    def day_for_ts(self, symbol: str, ts: int) -> date:
        reference = self.windows.reference
        group = reference.registry.get(symbol).calendar_group
        schedule = reference.calendar_groups[group]
        moment = bar_datetime(ts)
        return trading_day(moment, schedule) or moment.date()

    def contract_limit(self, symbol: str) -> int:
        """Consecutive expired contracts without bars that end a symbol: one expiry cycle."""
        return self.windows.contract_limit(symbol)

    def history_span(self, contract: Contract) -> tuple[date, date]:
        """The range where the store would hold this contract's bars, up to today or its expiry."""
        return self.windows.history_start(contract), min(contract.last_minute.date(), self.today())

    def session_span(self, symbol: str, day: date) -> tuple[int, int]:
        reference = self.windows.reference
        group = reference.registry.get(symbol).calendar_group
        session = expected_minutes(day, reference.calendar_groups[group])
        return to_ns(session[0].start), to_ns(session[-1].end)

    async def status(self, contract: Contract, first: date, last: date) -> list[StatusDay]:
        report = await self.store.status(
            StatusReport(
                SCHEMA_VERSION,
                ContractKey(contract.symbol, contract.expiry),
                first.isoformat(),
                last.isoformat(),
                self.clock(),
            )
        )
        return list(report.days)

    def _generated(self, symbol: str, first_year: int, last_year: int) -> list[Contract]:
        instrument = self.windows.reference.registry.get(symbol)
        return list(generate_contracts(instrument, self.windows.calendar(symbol), first_year, last_year))

    def _below_floor(self, contract: Contract) -> bool:
        floor = self.earliest.get(contract.symbol)
        return floor is not None and contract.last_minute.date() < floor


def _expiry(contract: Contract) -> str:
    return contract.expiry
