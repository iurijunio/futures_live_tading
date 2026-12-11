from __future__ import annotations

from contracts.bar_store.errors import StoreErrorCode
from contracts.reference import ReferenceData
from domain.expiry import ExpiryCalendar, generate_contracts
from domain.registry import UnknownSymbolError

from bar_store.batch_write.errors import WriteError
from bar_store.batch_write.models import ContractContext


def contract(reference: ReferenceData, symbol: str, expiry: str) -> ContractContext:
    try:
        instrument = reference.registry.get(symbol)
    except UnknownSymbolError as exc:
        raise WriteError(StoreErrorCode.UNKNOWN_CONTRACT, str(exc)) from exc
    schedule = reference.calendar_groups.get(instrument.calendar_group)
    holidays = reference.holidays.get(instrument.calendar_group)
    if schedule is None or holidays is None:
        raise WriteError(
            StoreErrorCode.UNKNOWN_CONTRACT,
            f"no reference data for calendar group {instrument.calendar_group!r}",
        )
    year = int(expiry[:4])
    available = generate_contracts(instrument, ExpiryCalendar(schedule, holidays), year, year)
    for generated in available:
        if generated.expiry == expiry:
            return ContractContext(generated, instrument, schedule, holidays)
    raise WriteError(StoreErrorCode.UNKNOWN_CONTRACT, f"unknown contract {symbol} {expiry}")
