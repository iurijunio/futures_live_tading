from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date

from contracts.bar_store import (
    SCHEMA_VERSION,
    ContractKey,
    StatusReport,
)
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.expiry import Contract, ExpiryCalendar, generate_contracts

from history_backfill.store import StoreClient

FINAL_STATUSES = frozenset({DayStatus.FINAL, DayStatus.FINAL_WITH_GAPS, DayStatus.FINAL_NO_DATA})
NON_TRADING_STATUSES = frozenset({DayStatus.CLOSED, DayStatus.NOT_LISTED, DayStatus.EXPIRED})
SKIPPED_STATUSES = FINAL_STATUSES | NON_TRADING_STATUSES | frozenset({DayStatus.IN_PROGRESS})
# Statuses that mean the store already holds bars. Calendar statuses are left out on purpose:
# they can stay unverified or unknown whatever is fetched, so they never prove that data exists.
DATA_STATUSES = frozenset({DayStatus.FINAL, DayStatus.FINAL_WITH_GAPS, DayStatus.IN_PROGRESS})


@dataclass(frozen=True, slots=True)
class LoadPlan:
    contract: Contract
    days: tuple[date, ...]  # pending days, newest first
    empty: bool  # every trading day is final_no_data in the store
    has_data: bool = False  # the store already holds bars for some trading day of the contract


class LoadPlanner:
    """Selects contracts and pending days from the registry and `bar_store.status`."""

    def __init__(
        self,
        store: StoreClient,
        reference: ReferenceData,
        earliest: Mapping[str, date],
        clock: Callable[[], int],
    ) -> None:
        self.store = store
        self.reference = reference
        self.earliest = earliest
        self.clock = clock

    def symbols(self) -> tuple[str, ...]:
        return self.reference.registry.symbols()

    def contracts(self, symbol: str) -> Iterator[Contract]:
        instrument = self.reference.registry.get(symbol)
        group = instrument.calendar_group
        calendar = ExpiryCalendar(self.reference.calendar_groups[group], self.reference.holidays[group])
        today = bar_datetime(self.clock()).date()
        floor = self.earliest.get(symbol)
        first_year = floor.year if floor is not None else date.min.year
        for year in range(today.year, first_year - 1, -1):
            monthly = generate_contracts(instrument, calendar, year, year)
            for contract in sorted(monthly, key=lambda item: item.expiry, reverse=True):
                if contract.first_minute.date() > today:
                    continue
                if floor is not None and contract.last_minute.date() < floor:
                    continue
                yield contract

    async def plan(self, contract: Contract) -> LoadPlan:
        first = contract.first_minute.date()
        floor = self.earliest.get(contract.symbol)
        if floor is not None and floor > first:
            first = floor
        last = contract.last_minute.date()
        if last < first:
            return LoadPlan(contract, (), False)
        key = ContractKey(contract.symbol, contract.expiry)
        report = await self.store.status(
            StatusReport(
                SCHEMA_VERSION,
                key,
                first.isoformat(),
                last.isoformat(),
                self.clock(),
            )
        )
        days = tuple(sorted(report.days, key=lambda day: day.trade_date, reverse=True))
        pending = tuple(
            date.fromisoformat(day.trade_date) for day in days if day.status not in SKIPPED_STATUSES
        )
        trading = tuple(day for day in days if day.status not in NON_TRADING_STATUSES)
        empty = bool(trading) and all(self.is_no_data(day.status) for day in trading)
        has_data = any(day.status in DATA_STATUSES for day in trading)
        return LoadPlan(contract, pending, empty, has_data)

    @staticmethod
    def is_no_data(status: DayStatus | None) -> bool:
        return status is DayStatus.FINAL_NO_DATA
