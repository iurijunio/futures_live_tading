from __future__ import annotations

from datetime import date

from contracts.reference import ReferenceData
from domain.expiry import Contract, ExpiryCalendar, shift_month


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

    def history_start(self, contract: Contract) -> date:
        """First day of the month one expiry cycle before the contract's previous expiry.

        The store check that asks whether a contract already has bars uses this range; the walk itself
        is not bounded by it.
        """
        cycle = self.cycle_months(contract.symbol)
        year, month = shift_month(contract.active_from.year, contract.active_from.month, -cycle)
        return date(year, month, 1)
