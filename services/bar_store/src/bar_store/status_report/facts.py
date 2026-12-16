from __future__ import annotations

from datetime import date

from domain.bar_status import DayFacts, FetchCoverage, FinalMark
from domain.expiry import Contract

from bar_store import final_marks, known_gaps
from bar_store.batch_write.models import ContractContext
from bar_store.status_report.reading import QueryData


def facts(data: QueryData, ctx: ContractContext, day: date) -> DayFacts:
    contract = ctx.contract
    pair = (contract.symbol, contract.expiry)
    key = (contract.symbol, contract.expiry, day)
    gaps = known_gaps.to_domain(
        known_gaps.select(data.gaps.get(pair, ()), contract, day, ctx.schedule),
        contract,
    )
    return DayFacts(
        stored=data.bars.get(key, ()),
        coverage=data.coverage.get(pair, FetchCoverage()),
        final=_final(data, contract, day),
        known_gaps=gaps,
        irregular_reason=ctx.holidays.irregular_reason(day),
    )


def _final(data: QueryData, contract: Contract, day: date) -> FinalMark | None:
    row = data.final.get((contract.symbol, contract.expiry, day))
    return None if row is None else final_marks.to_domain((row,), contract)
