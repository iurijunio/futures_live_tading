from __future__ import annotations

from collections.abc import Callable, MutableMapping, Sequence
from datetime import date, timedelta

from backfill_support import NS_PER_MINUTE, bar, session_bounds, status_day, status_result, write_result
from contracts.alerts import BackfillAlert, decode_alert
from contracts.bar_store import (
    SCHEMA_VERSION,
    BatchDayResult,
    CommitBatch,
    CommitBatchResult,
    ContractKey,
    FlagCounts,
    MarkFinal,
    MarkFinalResult,
    StageBars,
    StageBarsResult,
    StatusDay,
    StatusReport,
    StoreError,
    StoreErrorCode,
    WriteBars,
    decode_message,
    encode_message,
    staged_match,
)
from contracts.bars import BarMessage
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.calendar import expected_minutes
from domain.expiry import Contract
from domain.registry import Registry
from history_backfill.fetch import FetchOutcome, FetchResult
from msgspec import structs

FINAL_STATUSES = frozenset({DayStatus.FINAL, DayStatus.FINAL_WITH_GAPS, DayStatus.FINAL_NO_DATA})

ContractStatuses = MutableMapping[tuple[str, str], Sequence[StatusDay]]


class LoadBus:
    """Answers status in short pages, then accepts the writes and final marks."""

    def __init__(
        self,
        registry: Registry,
        statuses: ContractStatuses,
        *,
        page_size: int | None = None,
        empty_days: frozenset[date] = frozenset(),
        final_errors: frozenset[date] = frozenset(),
    ) -> None:
        self.registry = registry
        self.statuses = statuses
        self.page_size = page_size
        self.empty_days = empty_days
        self.final_errors = final_errors
        self.status_requests: list[StatusReport] = []
        self.writes: list[WriteBars] = []
        self.bars_since_mark: dict[tuple[str, str], int] = {}
        self.finals: list[MarkFinal] = []
        self.published: list[tuple[str, bytes]] = []
        self.staged: dict[str, list[StageBars]] = {}
        self.generations = 0

    async def request(self, subject: str, payload: bytes) -> bytes:
        message = decode_message(payload, self.registry)
        if isinstance(message, StatusReport):
            return self._status(message)
        if isinstance(message, WriteBars):
            self.writes.append(message)
            pair = (message.contract.symbol, message.contract.expiry)
            self.bars_since_mark[pair] = self.bars_since_mark.get(pair, 0) + len(message.bars)
            return encode_message(write_result(inserted=len(message.bars)), self.registry)
        if isinstance(message, MarkFinal):
            return self._final(message)
        if isinstance(message, StageBars):
            self.staged.setdefault(message.batch_id, []).append(message)
            result = StageBarsResult(SCHEMA_VERSION, message.batch_id, len(message.bars))
            return encode_message(result, self.registry)
        if isinstance(message, CommitBatch):
            return self._commit_batch(message)
        raise AssertionError(f"unexpected store subject: {subject}")

    async def publish(self, subject: str, payload: bytes) -> None:
        self.published.append((subject, payload))

    def _status(self, message: StatusReport) -> bytes:
        self.status_requests.append(message)
        first = date.fromisoformat(message.first_trade_date)
        last = date.fromisoformat(message.last_trade_date)
        key = (message.contract.symbol, message.contract.expiry)
        days = [
            day for day in self.statuses.get(key, ()) if first <= date.fromisoformat(day.trade_date) <= last
        ]
        if self.page_size is not None:
            days = days[: self.page_size]
        return encode_message(status_result(days), self.registry)

    def _final(self, message: MarkFinal) -> bytes:
        status, error, detail = self._apply_mark(message)
        if error is not None:
            return encode_message(StoreError(SCHEMA_VERSION, error, detail or ""), self.registry)
        return encode_message(MarkFinalResult(SCHEMA_VERSION, status), self.registry)

    def _apply_mark(self, message: MarkFinal) -> tuple[DayStatus | None, StoreErrorCode | None, str | None]:
        day = date.fromisoformat(message.trade_date)
        self.finals.append(message)
        if day in self.final_errors:
            return None, StoreErrorCode.STORAGE_FAILURE, "disk full"
        pair = (message.contract.symbol, message.contract.expiry)
        bars = self.bars_since_mark.pop(pair, 0)  # the day's bars are written just before its mark
        status = DayStatus.FINAL if bars and day not in self.empty_days else DayStatus.FINAL_NO_DATA
        self._record_status(message.contract, day, status)
        return status, None, None

    def _commit_batch(self, message: CommitBatch) -> bytes:
        staged = self.staged.pop(message.batch_id, [])
        if not staged_match(message, staged):
            error = StoreError(SCHEMA_VERSION, StoreErrorCode.UNKNOWN_BATCH, "staged days do not match")
            return encode_message(error, self.registry)
        marks = {
            (mark.contract.symbol, mark.contract.expiry, mark.trade_date): mark for mark in message.marks
        }
        entries: list[BatchDayResult] = []
        for stage in staged:
            key = (stage.contract.symbol, stage.contract.expiry, stage.trade_date)
            write = WriteBars(SCHEMA_VERSION, stage.contract, stage.fetch_record, stage.force, stage.bars)
            self.writes.append(write)
            pair = (stage.contract.symbol, stage.contract.expiry)
            self.bars_since_mark[pair] = self.bars_since_mark.get(pair, 0) + len(stage.bars)
            mark = marks.pop(key, None)
            entries.append(self._batch_entry(stage.contract, stage.trade_date, len(stage.bars), mark))
        for mark in marks.values():
            entries.append(self._batch_entry(mark.contract, mark.trade_date, 0, mark))
        self.generations += 1
        result = CommitBatchResult(SCHEMA_VERSION, self.generations, entries)
        return encode_message(result, self.registry)

    def _batch_entry(
        self, contract: ContractKey, day_str: str, inserted: int, mark: object | None
    ) -> BatchDayResult:
        status = None
        error_code = None
        error_detail = None
        if mark is not None:
            message = MarkFinal(SCHEMA_VERSION, mark.contract, mark.trade_date, mark.fetch_record)
            status, error_code, error_detail = self._apply_mark(message)
        zeros = FlagCounts(0, 0, 0, 0, 0, 0, 0)
        return BatchDayResult(
            contract=contract,
            trade_date=day_str,
            status=status,
            error_code=error_code,
            error_detail=error_detail,
            inserted=inserted,
            corrected=0,
            unchanged=0,
            flags=zeros,
            calendar_mismatch=[],
            forced=False,
            generation=self.generations,
        )

    def _record_status(self, key: ContractKey, day: date, status: DayStatus) -> None:
        pair = (key.symbol, key.expiry)
        days = list(self.statuses.get(pair, ()))
        for index, item in enumerate(days):
            if date.fromisoformat(item.trade_date) == day:
                days[index] = structs.replace(item, status=status, final=True)
                break
        self.statuses[pair] = tuple(days)


class FailingPublisher:
    async def publish(self, subject: str, payload: bytes) -> None:
        raise RuntimeError("alert bus is down")


class LoadFetcher:
    """Supplies one bar per requested minute, except on the configured empty starts."""

    def __init__(self, *, empty_starts: frozenset[int] = frozenset()) -> None:
        self.empty_starts = empty_starts
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        if start in self.empty_starts:
            bars: tuple[BarMessage, ...] = ()
        else:
            bars = tuple(
                bar(start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
                for index in range((end - start) // NS_PER_MINUTE)
            )
        outcome = FetchOutcome(True, True, True, 3, end + 30 * NS_PER_MINUTE)
        return FetchResult(bars, outcome)


def days_with_status(
    reference: ReferenceData,
    contract: Contract,
    status_for: Callable[[date], DayStatus],
) -> tuple[StatusDay, ...]:
    instrument = reference.registry.get(contract.symbol)
    schedule = reference.calendar_groups[instrument.calendar_group]
    days: list[StatusDay] = []
    day = contract.active_from.date()
    while day <= contract.last_minute.date():
        if expected_minutes(day, schedule):
            status = status_for(day)
            final = status in FINAL_STATUSES
            days.append(status_day(day, status, final=final))
        day += timedelta(days=1)
    return tuple(days)


def sessions_between(reference: ReferenceData, symbol: str, start: int, end: int) -> list[date]:
    """Trade dates whose session overlaps the range `start`..`end` (nanoseconds)."""
    schedule = reference.calendar_groups[reference.registry.get(symbol).calendar_group]
    day = bar_datetime(start).date() - timedelta(days=1)
    last = bar_datetime(end).date()
    days: list[date] = []
    while day <= last:
        if expected_minutes(day, schedule):
            session_start, session_end = session_bounds(reference, day, symbol)
            if session_start < end and session_end > start:
                days.append(day)
        day += timedelta(days=1)
    return days


class SessionFetcher:
    """Answers each request with bars for the sessions in it where `has_bars(expiry, day)` allows.

    A range request covers many days, so an answer is per session, not per request.
    """

    def __init__(
        self,
        reference: ReferenceData,
        has_bars: Callable[[str, date], bool] = lambda expiry, day: True,
        bars_per_session: int = 3,
    ) -> None:
        self.reference = reference
        self.has_bars = has_bars
        self.bars_per_session = bars_per_session
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        bars: list[BarMessage] = []
        for day in sessions_between(self.reference, symbol, start, end):
            if not self.has_bars(expiry, day):
                continue
            session_start, _ = session_bounds(self.reference, day, symbol)
            bars.extend(
                bar(session_start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
                for index in range(self.bars_per_session)
            )
        return FetchResult(tuple(bars), FetchOutcome(True, True, True, 1, end + 30 * NS_PER_MINUTE))

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)


def _alerts(bus: LoadBus) -> list[BackfillAlert]:
    return [decode_alert(payload) for _, payload in bus.published]
