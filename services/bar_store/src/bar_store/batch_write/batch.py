from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from time import perf_counter_ns
from typing import TYPE_CHECKING

from contracts.bar_store import (
    SCHEMA_VERSION,
    BatchDayResult,
    BatchMark,
    CommitBatch,
    CommitBatchResult,
    ContractKey,
    FetchRecord,
    FlagCounts,
    MarkFinalResult,
    StageBars,
    StageBarsResult,
    WriteBars,
    staged_match,
)
from contracts.bar_store.errors import StoreErrorCode
from contracts.bars import BarMessage
from contracts.errors import InvalidBarError
from domain.bar_status import DayStatus
from domain.batch_checks import BatchRejectError
from service_kit.logging import log_event

from bar_store.batch_write import plan as write_plan
from bar_store.batch_write.errors import WriteError, from_reject
from bar_store.batch_write.models import ContractContext

if TYPE_CHECKING:
    from bar_store.batch_write.writer import BatchWriter

DayKey = tuple[ContractKey, str]


@dataclass(slots=True)
class StagedDay:
    contract: ContractKey
    trade_date: str
    fetch_record: FetchRecord
    force: bool
    bars: list[BarMessage]


@dataclass(slots=True)
class AppliedWrite:
    ctx: ContractContext
    message: WriteBars
    plan: write_plan.WritePlan
    began: int


@dataclass(slots=True)
class AppliedMark:
    contract: ContractKey
    day: date
    status: DayStatus
    result: MarkFinalResult
    began: int


@dataclass(slots=True)
class StagedBatch:
    days: list[StagedDay]
    touched_at: datetime


@dataclass(slots=True)
class CompletedBatch:
    result: CommitBatchResult
    completed_at: datetime


@dataclass(slots=True)
class BatchEntry:
    contract: ContractKey
    trade_date: str
    applied_write: AppliedWrite | None = None
    applied_mark: AppliedMark | None = None
    error_code: StoreErrorCode | None = None
    error_detail: str | None = None


class BatchRunner:
    """Groups one request's day writes and final marks into one store commit."""

    def __init__(self, writer: BatchWriter) -> None:
        self.writer = writer
        self._staged: dict[str, StagedBatch] = {}
        self._completed: dict[str, CompletedBatch] = {}

    def drop_expired(self) -> None:
        now = self.writer.clock()
        timeout = timedelta(seconds=self.writer.store.config.staged_batch_timeout_seconds)
        for batch_id in [key for key, batch in self._staged.items() if now - batch.touched_at >= timeout]:
            batch = self._staged.pop(batch_id)
            log_event("batch_dropped", batch_id=batch_id, days=len(batch.days), reason="timeout")
        for batch_id in [key for key, done in self._completed.items() if now - done.completed_at >= timeout]:
            done = self._completed.pop(batch_id)
            log_event("batch_dropped", batch_id=batch_id, days=len(done.result.days), reason="timeout")

    def stage_bars(self, message: StageBars) -> StageBarsResult:
        self.drop_expired()
        now = self.writer.clock()
        batch = self._staged.get(message.batch_id)
        if batch is None:
            batch = StagedBatch([], now)
            self._staged[message.batch_id] = batch
        batch.touched_at = now
        for item in batch.days:
            if item.contract == message.contract and item.trade_date == message.trade_date:
                item.fetch_record = message.fetch_record
                item.force = message.force
                item.bars = list(message.bars)
                return StageBarsResult(SCHEMA_VERSION, message.batch_id, len(message.bars))
        batch.days.append(
            StagedDay(
                message.contract,
                message.trade_date,
                message.fetch_record,
                message.force,
                list(message.bars),
            )
        )
        return StageBarsResult(SCHEMA_VERSION, message.batch_id, len(message.bars))

    def commit_batch(self, message: CommitBatch) -> CommitBatchResult:
        self.drop_expired()
        completed = self._completed.get(message.batch_id)
        if completed is not None:
            return completed.result
        batch = self._staged.pop(message.batch_id, None)
        staged = batch.days if batch is not None else []
        if not staged_match(message, staged):
            raise WriteError(
                StoreErrorCode.UNKNOWN_BATCH, f"batch {message.batch_id} does not match staged days"
            )
        before = self.writer.state
        try:
            result = self._commit_days(message, staged)
        except Exception:  # put writer state and staged batch back before reporting
            self.writer.state = before
            if batch is not None:
                self._staged[message.batch_id] = batch
            raise
        self._completed[message.batch_id] = CompletedBatch(result, self.writer.clock())
        return result

    def _commit_days(self, message: CommitBatch, staged: list[StagedDay]) -> CommitBatchResult:
        entries, by_key, valid, meta = self._check_staged(staged)
        self._apply_staged_writes(valid, meta, by_key)
        self._apply_staged_marks(message, staged, by_key, entries)
        generation = self.writer.commit_state()
        results = [self._batch_day_result(entry, generation) for entry in entries]
        return CommitBatchResult(SCHEMA_VERSION, generation, results)

    def _check_staged(
        self, staged: list[StagedDay]
    ) -> tuple[list[BatchEntry], dict[DayKey, BatchEntry], dict[ContractKey, list[StagedDay]], dict]:
        entries: list[BatchEntry] = []
        by_key: dict[DayKey, BatchEntry] = {}
        valid: dict[ContractKey, list[StagedDay]] = {}
        meta: dict[DayKey, tuple[object, WriteBars, object, int]] = {}
        for stage in staged:
            key = (stage.contract, stage.trade_date)
            entry = BatchEntry(stage.contract, stage.trade_date)
            entries.append(entry)
            by_key[key] = entry
            try:
                meta[key] = self.writer.check_stage(stage)
            except (WriteError, BatchRejectError, InvalidBarError) as exc:
                entry.error_code, entry.error_detail = error_fields(exc)
                continue
            valid.setdefault(stage.contract, []).append(stage)
        return entries, by_key, valid, meta

    def _apply_staged_writes(
        self,
        valid: dict[ContractKey, list[StagedDay]],
        meta: dict,
        by_key: dict[DayKey, BatchEntry],
    ) -> None:
        for stages in valid.values():
            ctx, _, now, _ = meta[(stages[0].contract, stages[0].trade_date)]
            plan = self.writer.apply_writes(ctx, stages, now)
            for stage in stages:
                key = (stage.contract, stage.trade_date)
                ctx_s, message_s, _, began_s = meta[key]
                by_key[key].applied_write = AppliedWrite(ctx_s, message_s, plan, began_s)

    def _apply_staged_marks(
        self,
        message: CommitBatch,
        staged: list[StagedDay],
        by_key: dict[DayKey, BatchEntry],
        entries: list[BatchEntry],
    ) -> None:
        marks: dict[DayKey, BatchMark] = {(mark.contract, mark.trade_date): mark for mark in message.marks}
        for stage in staged:
            mark = marks.pop((stage.contract, stage.trade_date), None)
            entry = by_key[(stage.contract, stage.trade_date)]
            if mark is not None and entry.error_code is None:
                self._apply_mark(entry, mark)
        for mark in marks.values():
            entry = BatchEntry(mark.contract, mark.trade_date)
            entries.append(entry)
            self._apply_mark(entry, mark)

    def _apply_mark(self, entry: BatchEntry, mark: BatchMark) -> None:
        try:
            entry.applied_mark = self.writer.apply_mark(mark)
        except (WriteError, BatchRejectError, InvalidBarError) as exc:
            entry.error_code, entry.error_detail = error_fields(exc)

    def _batch_day_result(self, entry: BatchEntry, generation: int) -> BatchDayResult:
        zeros = FlagCounts(0, 0, 0, 0, 0, 0, 0)
        written = entry.applied_write
        if written is not None:
            day = parse_day(entry.trade_date)
            result = self.writer.write_result_day(written.plan, written.message.force, generation, day)
            self.writer.log_applied_write(written, day, result, generation)
            inserted, corrected, unchanged = result.inserted, result.corrected, result.unchanged
            flags, mismatch, forced = result.flags, result.calendar_mismatch, result.forced
        else:
            inserted = corrected = unchanged = 0
            flags, mismatch, forced = zeros, [], False
        marked = entry.applied_mark
        if marked is not None:
            log_mark(marked)
        return BatchDayResult(
            contract=entry.contract,
            trade_date=entry.trade_date,
            status=marked.status if marked is not None else None,
            error_code=entry.error_code,
            error_detail=entry.error_detail,
            inserted=inserted,
            corrected=corrected,
            unchanged=unchanged,
            flags=flags,
            calendar_mismatch=mismatch,
            forced=forced,
            generation=generation,
        )


def log_mark(applied: AppliedMark) -> None:
    log_event(
        "final_marked",
        contract=f"{applied.contract.symbol} {applied.contract.expiry}",
        trade_date=applied.day.isoformat(),
        status=applied.status.value,
        duration_ns=perf_counter_ns() - applied.began,
    )


def empty_counts(stage: StagedDay) -> dict[str, int | None]:
    return {
        "inserted": 0,
        "corrected": 0,
        "unchanged": 0,
        "flagged": 0,
        "first_ts": stage.fetch_record.requested_start,
        "last_ts": stage.fetch_record.requested_end,
    }


def error_fields(exc: Exception) -> tuple[StoreErrorCode, str]:
    if isinstance(exc, WriteError):
        return exc.code, exc.detail
    if isinstance(exc, BatchRejectError):
        error = from_reject(exc)
        return error.code, error.detail
    return StoreErrorCode.INVALID_BAR, str(exc)


def parse_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise WriteError(StoreErrorCode.INVALID_BAR, f"invalid trade date {value!r}") from exc
