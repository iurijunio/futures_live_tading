from __future__ import annotations

from datetime import date

from domain.bar_status import DayFacts, FinalMark
from domain.expiry import Contract

from bar_store import fetch_records, final_marks, known_gaps
from bar_store.batch_write.models import ContractContext
from bar_store.status_report.reading import QueryData


def facts(data: QueryData, ctx: ContractContext, day: date) -> DayFacts:
    contract = ctx.contract
    key = (contract.symbol, contract.expiry, day)
    gaps = known_gaps.to_domain(
        known_gaps.select(data.gaps, contract, day, ctx.schedule),
        contract,
    )
    return DayFacts(
        stored=data.bars.get(key, ()),
        coverage=fetch_records.coverage(data.fetch, contract, day, ctx.schedule),
        final=_final(data, contract, day),
        known_gaps=gaps,
        irregular_reason=ctx.holidays.irregular_reason(day),
    )


def _final(data: QueryData, contract: Contract, day: date) -> FinalMark | None:
    for row in data.final:
        if row["symbol"] == contract.symbol and row["expiry"] == contract.expiry and row["trade_date"] == day:
            return final_marks.to_domain((row,), contract)
    return None
