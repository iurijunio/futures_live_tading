from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from contracts.reference import ReferenceData
from domain.bar_status import (
    ContractCoverage,
    DayFacts,
    MinuteStatus,
    MinuteStatusInput,
    contract_life_status,
    market_wide_gap,
    minute_status_ranges,
    session_window,
)
from domain.calendar import MinuteRange, expected_minutes
from domain.expiry import ExpiryCalendar, generate_contracts

from bar_store.batch_write.models import ContractContext
from bar_store.status_report import facts as day_facts
from bar_store.status_report.reading import QueryData

OUTSIDE_YEARS = 1
MARKET_WIDE_MIN_SYMBOLS = 2


@dataclass(frozen=True, slots=True)
class GroupCheck:
    """All group candidates for the requested days, backed by one request's data."""

    data: QueryData
    contexts: Mapping[date, tuple[ContractContext, ...]]
    minimum_minutes: int

    def reason(self, day: date, as_of: datetime) -> str | None:
        entries = _coverage(self.contexts.get(day, ()), self.data, day, as_of)
        if market_wide_gap(entries, self.minimum_minutes):
            return "market_wide_gap"
        return None


def contexts(
    reference: ReferenceData,
    ctx: ContractContext,
    days: Sequence[date],
) -> dict[date, tuple[ContractContext, ...]]:
    symbols = [
        symbol
        for symbol, instrument in reference.registry.instruments.items()
        if instrument.calendar_group == ctx.instrument.calendar_group
    ]
    if len(symbols) < MARKET_WIDE_MIN_SYMBOLS or not days:
        return {}
    first_year, last_year = min(d.year for d in days), max(d.year for d in days)
    generated = {}
    for symbol in symbols:
        instrument = reference.registry.get(symbol)
        calendar = ExpiryCalendar(ctx.schedule, ctx.holidays)
        for year in range(first_year - OUTSIDE_YEARS, last_year + OUTSIDE_YEARS + 1):
            generated[(symbol, year)] = generate_contracts(instrument, calendar, year, year)
    result: dict[date, tuple[ContractContext, ...]] = {}
    for day in days:
        window = expected_minutes(day, ctx.schedule)
        found: dict[tuple[str, str], ContractContext] = {}
        for symbol in symbols:
            instrument = reference.registry.get(symbol)
            for year in range(day.year - OUTSIDE_YEARS, day.year + OUTSIDE_YEARS + 1):
                for contract in generated[(symbol, year)]:
                    if contract_life_status(contract, window) is not None:
                        continue
                    found[(symbol, contract.expiry)] = ContractContext(
                        contract, instrument, ctx.schedule, ctx.holidays
                    )
        result[day] = tuple(found.values())
    return result


def check(
    data: QueryData,
    ctx: ContractContext,
    candidates: Mapping[date, tuple[ContractContext, ...]],
) -> GroupCheck:
    return GroupCheck(data, candidates, ctx.schedule.market_wide_gap_minutes)


def contract_pairs(contexts: Mapping[date, tuple[ContractContext, ...]]) -> Iterable[tuple[str, str]]:
    for group in contexts.values():
        for item in group:
            yield item.contract.symbol, item.contract.expiry


def _coverage(
    contexts: tuple[ContractContext, ...],
    data: QueryData,
    day: date,
    as_of: datetime,
) -> tuple[ContractCoverage, ...]:
    chosen: dict[str, tuple[ContractContext, int]] = {}
    for item in contexts:
        contract = item.contract
        key = (contract.symbol, contract.expiry, day)
        count = data.counts.get(key, 0)
        current = chosen.get(contract.symbol)
        if current is None or count > current[1]:
            chosen[contract.symbol] = (item, count)
    return tuple(
        ContractCoverage(
            symbol=symbol,
            expiry=item.contract.expiry,
            bar_count=count,
            missing=_reported_ranges(item, day, day_facts.facts(data, item, day), as_of),
        )
        for symbol, (item, count) in chosen.items()
    )


def _reported_ranges(
    ctx: ContractContext,
    day: date,
    facts: DayFacts,
    as_of: datetime,
) -> tuple[MinuteRange, ...]:
    if (
        not facts.coverage.complete
        or not facts.coverage.connected
        or not facts.coverage.ranges
        or facts.irregular_reason is not None
    ):
        return ()
    classified = minute_status_ranges(
        MinuteStatusInput(
            contract=ctx.contract,
            day=day,
            schedule=ctx.schedule,
            holidays=ctx.holidays,
            as_of=as_of,
            scope=session_window(expected_minutes(day, ctx.schedule)),
            stored=facts.stored,
            coverage=facts.coverage,
            irregular_reason=facts.irregular_reason,
        )
    )
    return tuple(
        value
        for group in classified
        if group.status is MinuteStatus.NO_BAR_REPORTED
        for value in group.ranges
    )
