from __future__ import annotations

from datetime import date, datetime, timedelta

from contracts.bar_files import TableName
from contracts.bars import BarMessage
from domain.bar_quality import bar_datetime
from domain.bar_status import (
    DayFacts,
    DayStatusInput,
    MinuteStatus,
    MinuteStatusInput,
    minute_status_ranges,
    session_window,
)
from domain.calendar import MinuteRange, expected_minutes

from bar_store import fetch_records, final_marks, known_gaps
from bar_store.batch_write.models import ContractContext
from bar_store.batch_write.state import TableState


def facts(ctx: ContractContext, day: date, state: TableState) -> DayFacts:
    contract_key = (ctx.contract.symbol, ctx.contract.expiry)
    stored = tuple(
        MinuteRange(bar_datetime(int(row["ts"])), bar_datetime(int(row["ts"])) + timedelta(minutes=1))
        for row in state.day_rows(ctx.contract.symbol, ctx.contract.expiry, day)
    )
    records = list(state.contract_rows(TableName.FETCH_RECORDS, contract_key))
    coverage = fetch_records.coverage(records, ctx.contract, day, ctx.schedule)
    gaps = known_gaps.to_domain(
        known_gaps.select(
            list(state.contract_rows(TableName.KNOWN_GAPS, contract_key)),
            ctx.contract,
            day,
            ctx.schedule,
        ),
        ctx.contract,
    )
    marks = {
        (str(row["symbol"]), str(row["expiry"]), row["trade_date"]): row
        for row in state.contract_rows(TableName.FINAL_MARKS, contract_key)
    }
    mark_row = marks.get(final_marks.key(ctx.contract, day))
    mark = final_marks.to_domain((mark_row,) if mark_row is not None else (), ctx.contract)
    return DayFacts(
        stored=stored,
        coverage=coverage,
        final=mark,
        known_gaps=gaps,
        irregular_reason=ctx.holidays.irregular_reason(day),
    )


def request(
    ctx: ContractContext,
    day: date,
    day_facts: DayFacts,
    as_of: datetime,
) -> DayStatusInput:
    return DayStatusInput(
        contract=ctx.contract,
        day=day,
        schedule=ctx.schedule,
        holidays=ctx.holidays,
        as_of=as_of,
        facts=day_facts,
    )


def missing_ranges(
    ctx: ContractContext,
    day: date,
    day_facts: DayFacts,
    as_of: datetime,
) -> tuple[MinuteRange, ...]:
    classified = minute_status_ranges(
        MinuteStatusInput(
            contract=ctx.contract,
            day=day,
            schedule=ctx.schedule,
            holidays=ctx.holidays,
            as_of=as_of,
            scope=session_window(expected_minutes(day, ctx.schedule)),
            stored=day_facts.stored,
            coverage=day_facts.coverage,
            irregular_reason=day_facts.irregular_reason,
        )
    )
    missing: list[MinuteRange] = []
    for status in classified:
        if status.status is MinuteStatus.MISSING:
            missing.extend(status.ranges)
    return tuple(missing)


def has_flags(bar: BarMessage, state: TableState) -> bool:
    return state.has_flags(bar.symbol, bar.expiry, bar.ts)
