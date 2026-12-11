from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta

from contracts.bar_files import FileManifest, current_files
from contracts.bar_store import (
    CalendarRow,
    ContractKey,
    LastTs,
    LastTsResult,
    MinuteRange,
    MinuteStatusRange,
    StatusDay,
    StatusReport,
    StatusReportResult,
    encode_message,
)
from contracts.reference import ReferenceData, holiday_file
from domain.bar_quality import bar_datetime
from domain.bar_status import (
    DayFacts,
    DayReport,
    DayStatus,
    DayStatusInput,
    build_day_report,
)
from domain.calendar import MinuteRange as DomainMinuteRange
from domain.calendar import WeeklySchedule, expected_minutes

from bar_store.batch_write.models import ContractContext
from bar_store.batch_write.resolve import contract as resolve_contract
from bar_store.status_report import facts as day_facts
from bar_store.status_report import group as group_check
from bar_store.status_report.group import GroupCheck
from bar_store.status_report.reading import ManifestReader, QueryData
from bar_store.storage import BarStore, StorageError

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
MAX_REPLY_BYTES = 1_000_000
DETAILED_DAYS = frozenset({DayStatus.NO_DATA})


@dataclass(frozen=True, slots=True)
class ReportContext:
    contract: ContractContext
    as_of: datetime
    data: QueryData
    preliminary: dict[date, DayReport]
    detailed: frozenset[date]
    check: GroupCheck


class StatusReader:
    """Reads one committed generation and delegates every status decision to domain."""

    def __init__(self, store: BarStore, reference: ReferenceData) -> None:
        self.store = store
        self.reference = reference

    def last_ts(self, message: LastTs) -> LastTsResult:
        ctx = self._context(message.contract)
        manifest = self._manifest()
        with ManifestReader(self.store.config.data_dir, manifest) as reader:
            ts = reader.last_ts(ctx.contract.symbol, ctx.contract.expiry)
        return LastTsResult(schema_version=1, ts=ts)

    def report(self, message: StatusReport) -> StatusReportResult:
        ctx = self._context(message.contract)
        first, last, as_of = _bounds(message)
        days = _report_days(first, last, ctx.schedule)
        preliminary = {day: build_day_report(_request(ctx, day, as_of, DayFacts())) for day in days}
        detailed = tuple(day for day in days if preliminary[day].status in DETAILED_DAYS)
        candidates = group_check.contexts(self.reference, ctx, detailed)
        data = self._load(ctx, candidates, first, last)
        check = group_check.check(data, ctx, candidates)
        work = ReportContext(ctx, as_of, data, preliminary, frozenset(detailed), check)
        result: list[StatusDay] = []
        for day in days:
            report = _report(work, day)
            candidate = _status_day(ctx, report)
            if not _fits([*result, candidate], self.reference):
                break
            result.append(candidate)
        return StatusReportResult(schema_version=1, days=result)

    def _load(
        self,
        ctx: ContractContext,
        candidates: dict[date, tuple[ContractContext, ...]],
        first: date,
        last: date,
    ) -> QueryData:
        manifest = self._manifest()
        pairs = {pair for pair in group_check.contract_pairs(candidates)}
        pairs.add((ctx.contract.symbol, ctx.contract.expiry))
        symbols = {symbol for symbol, _ in pairs}
        with ManifestReader(self.store.config.data_dir, manifest) as reader:
            return reader.load(pairs, symbols, first, last)

    def _context(self, key: ContractKey) -> ContractContext:
        return resolve_contract(self.reference, key.symbol, key.expiry)

    def _manifest(self) -> FileManifest:
        manifest = current_files(self.store.config.data_dir)
        if manifest is None:
            raise StorageError("no committed generation exists")
        return manifest


def _report(work: ReportContext, day: date) -> DayReport:
    ctx = work.contract
    if day not in work.detailed:
        return work.preliminary[day]
    facts = day_facts.facts(work.data, ctx, day)
    report = build_day_report(_request(ctx, day, work.as_of, facts))
    reason = work.check.reason(day, work.as_of)
    if reason is None:
        return report
    return build_day_report(_request(ctx, day, work.as_of, replace(facts, irregular_reason=reason)))


def _request(
    ctx: ContractContext,
    day: date,
    as_of: datetime,
    facts: DayFacts,
) -> DayStatusInput:
    return DayStatusInput(
        contract=ctx.contract,
        day=day,
        schedule=ctx.schedule,
        holidays=ctx.holidays,
        as_of=as_of,
        facts=facts,
    )


def _bounds(message: StatusReport) -> tuple[date, date, datetime]:
    try:
        first = date.fromisoformat(message.first_trade_date)
        last = date.fromisoformat(message.last_trade_date)
    except ValueError as exc:
        raise ValueError(f"invalid trade date range: {exc}") from exc
    if last < first:
        raise ValueError("last_trade_date is before first_trade_date")
    return first, last, bar_datetime(message.as_of)


def _report_days(first: date, last: date, schedule: WeeklySchedule) -> tuple[date, ...]:
    days: list[date] = []
    current = first
    while current <= last:
        if expected_minutes(current, schedule):
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def _fits(days: list[StatusDay], reference: ReferenceData) -> bool:
    result = StatusReportResult(schema_version=1, days=days)
    return len(encode_message(result, reference.registry)) <= MAX_REPLY_BYTES


def _status_day(ctx: ContractContext, report: DayReport) -> StatusDay:
    return StatusDay(
        trade_date=report.day.isoformat(),
        status=report.status,
        kind=report.kind,
        reason=report.reason,
        calendar_row=_calendar_row(ctx, report.day),
        minutes=[
            MinuteStatusRange(
                status=item.status,
                ranges=[_minute_range(value) for value in item.ranges],
            )
            for item in report.minutes
        ],
    )


def _calendar_row(ctx: ContractContext, day: date) -> CalendarRow | None:
    if ctx.holidays.irregular_reason(day) is None:
        return None
    return CalendarRow(calendar_file=holiday_file(ctx.holidays.group), row_key=day.isoformat())


def _minute_range(value: DomainMinuteRange) -> MinuteRange:
    return MinuteRange(start=_to_ns(value.start), end=_to_ns(value.end))


def _to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND
