from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from contracts.bar_files import MANIFEST_FILE, FileManifest, current_files
from contracts.bar_store import (
    SCHEMA_VERSION,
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
    as_utc,
    build_day_report,
    contract_life_status,
    final_is_active,
    unverified_last_day,
)
from domain.bars import to_ns
from domain.calendar import CalendarStatus, WeeklySchedule, expected_minutes
from domain.calendar import MinuteRange as DomainMinuteRange

from bar_store.batch_write.models import ContractContext
from bar_store.batch_write.resolve import contract as resolve_contract
from bar_store.status_report import facts as day_facts
from bar_store.status_report import group as group_check
from bar_store.status_report.group import GroupCheck
from bar_store.status_report.reading import ManifestReader, QueryData, StatusCache
from bar_store.storage import BarStore, StorageError

MAX_REPLY_BYTES = 1_000_000
# Days whose status can hide stored bars or a final mark behind the calendar are read in full.
DETAILED_DAYS = frozenset(
    {DayStatus.NO_DATA, DayStatus.UNKNOWN_CALENDAR, DayStatus.UNVERIFIED_CALENDAR, DayStatus.IN_PROGRESS}
)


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
        self.cache = StatusCache(store.config.status_cache_idle_seconds)
        self._manifest_payload: bytes | None = None
        self._manifest_value: FileManifest | None = None

    def last_ts(self, message: LastTs) -> LastTsResult:
        ctx = self._context(message.contract)
        manifest = self._manifest()
        with ManifestReader(self.store.config.data_dir, manifest, self.cache) as reader:
            ts = reader.last_ts(ctx.contract.symbol, ctx.contract.expiry)
        return LastTsResult(schema_version=SCHEMA_VERSION, ts=ts)

    def report(self, message: StatusReport) -> StatusReportResult:
        ctx = self._context(message.contract)
        first, last, as_of = _bounds(message)
        days = _report_days(first, last, ctx.schedule)
        statuses = {day: _preliminary_status(ctx, day, as_of) for day in days}
        detailed = tuple(day for day in days if statuses[day] in DETAILED_DAYS)
        preliminary = {
            day: build_day_report(_request(ctx, day, as_of, DayFacts()))
            for day in days
            if statuses[day] not in DETAILED_DAYS
        }
        candidates = group_check.contexts(self.reference, ctx, detailed)
        data = self._load(ctx, candidates, first, last)
        check = group_check.check(data, ctx, candidates)
        work = ReportContext(ctx, as_of, data, preliminary, frozenset(detailed), check)
        result: list[StatusDay] = []
        registry = self.reference.registry
        empty = len(encode_message(StatusReportResult(SCHEMA_VERSION, []), registry))
        size = empty
        for day in days:
            report, final = _report(work, day)
            candidate = _status_day(ctx, report, final)
            single = len(encode_message(StatusReportResult(SCHEMA_VERSION, [candidate]), registry))
            added = single - empty + (1 if result else 0)
            if size + added > MAX_REPLY_BYTES:
                break
            result.append(candidate)
            size += added
        return StatusReportResult(schema_version=SCHEMA_VERSION, days=result)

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
        with ManifestReader(self.store.config.data_dir, manifest, self.cache) as reader:
            return reader.load(pairs, symbols, first, last)

    def _context(self, key: ContractKey) -> ContractContext:
        return resolve_contract(self.reference, key.symbol, key.expiry)

    def _manifest(self) -> FileManifest:
        path = self.store.config.data_dir / MANIFEST_FILE
        payload = path.read_bytes()
        if payload != self._manifest_payload:
            manifest = current_files(self.store.config.data_dir)
            if manifest is None:
                raise StorageError("no committed generation exists")
            self._manifest_payload = payload
            self._manifest_value = manifest
        if self._manifest_value is None:
            raise StorageError("no committed generation exists")
        return self._manifest_value


def _report(work: ReportContext, day: date) -> tuple[DayReport, bool]:
    ctx = work.contract
    if day not in work.detailed:
        return work.preliminary[day], False
    facts = day_facts.facts(work.data, ctx, day)
    final = final_is_active(facts.final, facts.known_gaps, work.as_of, ctx.contract, day)
    report = build_day_report(_request(ctx, day, work.as_of, facts))
    reason = work.check.reason(day, work.as_of)
    if reason is None:
        return report, final
    overridden = replace(facts, irregular_reason=reason)
    return build_day_report(_request(ctx, day, work.as_of, overridden)), final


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


def _preliminary_status(ctx: ContractContext, day: date, as_of: datetime) -> DayStatus:
    session = expected_minutes(day, ctx.schedule)
    life = contract_life_status(ctx.contract, session)
    if life is not None:
        return life
    kind = ctx.holidays.day_kind(day)
    if kind is CalendarStatus.UNKNOWN:
        return DayStatus.UNKNOWN_CALENDAR
    if unverified_last_day(ctx.contract, ctx.schedule, day):
        return DayStatus.UNVERIFIED_CALENDAR
    if kind is CalendarStatus.HOLIDAY_CLOSED:
        return DayStatus.CLOSED
    if session and as_utc(as_of) < session[-1].end:
        return DayStatus.IN_PROGRESS
    return DayStatus.NO_DATA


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


def _status_day(ctx: ContractContext, report: DayReport, final: bool) -> StatusDay:
    return StatusDay(
        final=final,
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
    return MinuteRange(start=to_ns(value.start), end=to_ns(value.end))
