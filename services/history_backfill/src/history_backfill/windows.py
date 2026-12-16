from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from contracts.reference import ReferenceData
from domain.expiry import Contract, ExpiryCalendar, generate_contracts, shift_month

LISTING_YEARS_AHEAD = 2


class ContractWindow:
    """Calendars and expiry cycles of the registry's instruments.

    A contract has no start of its own: the data source sets it by returning bars, so this only
    knows the calendar of each symbol and how many months one expiry cycle spans.
    """

    def __init__(self, reference: ReferenceData) -> None:
        self.reference = reference

    def calendar(self, symbol: str) -> ExpiryCalendar:
        group = self.reference.registry.get(symbol).calendar_group
        return ExpiryCalendar(self.reference.calendar_groups[group], self.reference.holidays[group])

    def cycle_months(self, symbol: str) -> int:
        return 12 // len(self.reference.registry.get(symbol).listed_months)

    def contract_limit(self, symbol: str) -> int:
        """Consecutive contracts without bars that end a forward walk: one expiry cycle."""
        return len(self.reference.registry.get(symbol).listed_months)

    def contracts_from(self, symbol: str, day: date) -> Iterator[Contract]:
        """Contracts trading on or after `day`, nearest first; later ones are asked until a cycle is empty."""
        instrument = self.reference.registry.get(symbol)
        contracts = generate_contracts(
            instrument, self.calendar(symbol), day.year - 1, day.year + LISTING_YEARS_AHEAD
        )
        for contract in sorted(contracts, key=lambda item: item.last_minute):
            if contract.last_minute.date() >= day:
                yield contract

    def history_start(self, contract: Contract) -> date:
        """First day of the month one expiry cycle before the contract's previous expiry.

        The store check that asks whether a contract already has bars uses this range; the walk itself
        is not bounded by it.
        """
        cycle = self.cycle_months(contract.symbol)
        year, month = shift_month(contract.active_from.year, contract.active_from.month, -cycle)
        return date(year, month, 1)


@dataclass(slots=True)
class ForwardWalk:
    """Stops after one listing cycle of consecutive contracts with no bars."""

    limit: int
    misses: int = 0

    def add(self, found: bool) -> bool:
        """True while later contracts should still be asked."""
        self.misses = 0 if found else self.misses + 1
        return self.misses < self.limit
