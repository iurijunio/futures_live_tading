from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from queue import Empty, Queue
from threading import Thread
from time import perf_counter_ns

from contracts.bar_files import TableName
from contracts.bar_store import (
    SCHEMA_VERSION,
    BatchMark,
    CommitBatch,
    CommitBatchResult,
    ContractKey,
    FlagCounts,
    MarkFinal,
    MarkFinalResult,
    StageBars,
    StageBarsResult,
    WriteBars,
    WriteResult,
)
from contracts.bar_store.errors import StoreErrorCode
from contracts.bars import BarMessage, validate_bar
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime, flag_batch
from domain.bar_status import build_day_report, final_is_active
from domain.batch_checks import (
    Batch,
    BatchRejectError,
    check_batch,
    check_final_before_close,
    check_final_day_guard,
)
from domain.calendar import MinuteRange
from service_kit.logging import log_event

from bar_store import fetch_records, final_marks, known_gaps, load_log
from bar_store.batch_write import context as quality_context
from bar_store.batch_write import day as day_rules
from bar_store.batch_write import plan as write_plan
from bar_store.batch_write.batch import (
    AppliedMark,
    AppliedWrite,
    BatchRunner,
    StagedDay,
    empty_counts,
    log_mark,
    parse_day,
)
from bar_store.batch_write.errors import WriteError, from_reject
from bar_store.batch_write.models import BarValues, ContractContext, FetchTime, LoadEntry
from bar_store.batch_write.resolve import contract as resolve_contract
from bar_store.batch_write.state import StateUpdates, TableState
from bar_store.storage import BarStore

Work = tuple[Future, Callable[[], object]]
Clock = Callable[[], datetime]
WriteBarsPlan = write_plan.WritePlan


@dataclass(frozen=True, slots=True)
class FinalPlan:
    ctx: ContractContext
    day: date
    fetched_at: int
    missing: tuple[MinuteRange, ...]
    now: datetime


class BatchWriter:
    """Serializes writes through one queue and performs all storage calls in a worker thread."""

    def __init__(
        self,
        store: BarStore,
        reference: ReferenceData,
        clock: Clock | None = None,
    ) -> None:
        self.store = store
        self.reference = reference
        self.clock = clock or (lambda: datetime.now(UTC))
        self.state = TableState()
        self._queue: Queue[Work | None] = Queue()
        self._thread: Thread | None = None
        self._batch = BatchRunner(self)

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("the batch writer is already started")
        self.state = TableState.load(self.store)
        self._thread = Thread(target=self._run, name="bar_store_writer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread is None:
            return
        self._queue.put(None)
        self._thread.join()
        self._thread = None

    def write(self, message: WriteBars) -> WriteResult:
        result = self._submit(lambda: self._write(message))
        if not isinstance(result, WriteResult):
            raise TypeError("write worker returned the wrong result")
        return result

    def mark_final(self, message: MarkFinal) -> MarkFinalResult:
        result = self._submit(lambda: self._mark_final(message))
        if not isinstance(result, MarkFinalResult):
            raise TypeError("write worker returned the wrong result")
        return result

    def stage_bars(self, message: StageBars) -> StageBarsResult:
        result = self._submit(lambda: self._batch.stage_bars(message))
        if not isinstance(result, StageBarsResult):
            raise TypeError("write worker returned the wrong result")
        return result

    def commit_batch(self, message: CommitBatch) -> CommitBatchResult:
        result = self._submit(lambda: self._batch.commit_batch(message))
        if not isinstance(result, CommitBatchResult):
            raise TypeError("write worker returned the wrong result")
        return result

    def _submit(self, work: Callable[[], object]) -> object:
        if self._thread is None:
            raise RuntimeError("the batch writer is not started")
        future: Future = Future()
        self._queue.put((future, work))
        return future.result()

    def _run(self) -> None:
        timeout = self.store.config.staged_batch_timeout_seconds
        while True:
            try:
                work = self._queue.get(timeout=timeout)
            except Empty:
                self._batch.drop_expired()
                continue
            if work is None:
                return
            future, operation = work
            try:
                future.set_result(operation())
            except (WriteError, BatchRejectError, ValueError, RuntimeError, TypeError) as exc:
                future.set_exception(exc)
            except Exception as exc:  # noqa: BLE001 - a worker must report every failure
                future.set_exception(exc)

    def _write(self, message: WriteBars) -> WriteResult:
        began = perf_counter_ns()
        now = self.clock()
        ctx = resolve_contract(self.reference, message.contract.symbol, message.contract.expiry)
        self._check(ctx, message, now)
        plan = self._apply_bars(ctx, message.bars, now)
        self._reopen_final_days(ctx, plan, now)
        if plan.updates.changed:
            batch = write_plan.BatchRecord(ctx, message.fetch_record, message.force, began, now)
            self._record_batch(plan, batch)
            self.state = self.state.staged(plan.updates)
        generation = self.commit_state()
        result = self.write_result(plan, message.force, generation)
        self.log_write(ctx, message, result, plan.updates, began)
        return result

    def check_stage(self, stage: StagedDay) -> tuple[ContractContext, WriteBars, datetime, int]:
        began = perf_counter_ns()
        now = self.clock()
        message = WriteBars(SCHEMA_VERSION, stage.contract, stage.fetch_record, stage.force, stage.bars)
        ctx = self.prepare_contract(stage.contract)
        self._check_stage(ctx, message, parse_day(stage.trade_date), now)
        return ctx, message, now, began

    def _check_stage(self, ctx: ContractContext, message: WriteBars, day: date, now: datetime) -> None:
        for bar in message.bars:
            validate_bar(bar, self.reference.registry)
        record = message.fetch_record
        fetch = FetchTime(bar_datetime(record.fetched_at)) if record is not None else None
        batch = Batch(ctx.contract, message.bars, fetch, message.force)
        try:
            check_batch(batch, self.reference.registry)
            self._check_final_day(ctx, day, message.bars, message.force, now)
        except BatchRejectError as exc:
            raise from_reject(exc) from exc

    def apply_writes(self, ctx: ContractContext, stages: list[StagedDay], now: datetime) -> WriteBarsPlan:
        began = perf_counter_ns()
        bars = [bar for stage in stages for bar in stage.bars]
        plan = self._apply_bars(ctx, bars, now)
        self._reopen_final_days(ctx, plan, now)
        if not plan.updates.changed:
            return plan
        duration = perf_counter_ns() - began
        for stage in stages:
            day = parse_day(stage.trade_date)
            plan.updates.append(TableName.FETCH_RECORDS, fetch_records.row(ctx.contract, stage.fetch_record))
            counts = plan.days.get(day, empty_counts(stage))
            entry = LoadEntry(
                contract=ContractKey(ctx.contract.symbol, ctx.contract.expiry),
                fetch_record=stage.fetch_record,
                trade_date=day,
                inserted=int(counts["inserted"]),
                corrected=int(counts["corrected"]),
                unchanged=int(counts["unchanged"]),
                flagged=int(counts["flagged"]),
                first_ts=int(counts["first_ts"]),
                last_ts=int(counts["last_ts"]),
                forced=stage.force,
                duration_ns=duration,
                written_at=now,
            )
            plan.updates.append(TableName.LOAD_LOG, load_log.row(entry))
        self.state = self.state.staged(plan.updates)
        return plan

    def apply_mark(self, mark: BatchMark) -> AppliedMark:
        began = perf_counter_ns()
        now = self.clock()
        ctx = self.prepare_contract(mark.contract)
        day = parse_day(mark.trade_date)
        fetched = bar_datetime(mark.fetch_record.fetched_at)
        try:
            check_final_before_close(day, fetched, ctx.schedule)
        except BatchRejectError as exc:
            raise from_reject(exc) from exc
        updates = StateUpdates()
        log = updates.appended.setdefault(TableName.FETCH_RECORDS, [])
        fetch_records.append(log, ctx.contract, mark.fetch_record)
        staged = self.state.staged(updates)
        facts = day_rules.facts(ctx, day, staged)
        plan = FinalPlan(
            ctx,
            day,
            mark.fetch_record.fetched_at,
            day_rules.missing_ranges(ctx, day, facts, now),
            now,
        )
        marks = self._record_mark(updates, plan)
        updated = self.state.staged(updates)
        facts = replace(
            facts, final=final_marks.to_domain((marks[final_marks.key(ctx.contract, day)],), ctx.contract)
        )
        report = build_day_report(day_rules.request(ctx, day, facts, now))
        self.state = updated
        return AppliedMark(
            mark.contract,
            day,
            report.status,
            MarkFinalResult(SCHEMA_VERSION, report.status),
            began,
        )

    def commit_state(self) -> int:
        if not self.state.dirty_bars and not self.state.dirty_small:
            return self.store.current().generation
        updated = self.state
        manifest = self.store.commit(updated.to_updates(), replace_bar_groups=True)
        self.state = replace(updated, dirty_bars=set(), dirty_small={})
        return manifest.generation

    def prepare_contract(self, key: ContractKey) -> ContractContext:
        return resolve_contract(self.reference, key.symbol, key.expiry)

    def _check(self, ctx: ContractContext, message: WriteBars, now: datetime) -> None:
        for bar in message.bars:
            validate_bar(bar, self.reference.registry)
        record = message.fetch_record
        fetch = FetchTime(bar_datetime(record.fetched_at)) if record is not None else None
        batch = Batch(ctx.contract, message.bars, fetch, message.force)
        try:
            check_batch(batch, self.reference.registry)
            self._check_final_days(ctx, message, batch, now)
        except BatchRejectError as exc:
            raise from_reject(exc) from exc

    def _check_final_days(
        self,
        ctx: ContractContext,
        message: WriteBars,
        batch: Batch,
        now: datetime,
    ) -> None:
        groups = write_plan.group_by_day(ctx, message.bars)
        for day, bars in groups.items():
            self._check_final_day(ctx, day, bars, message.force, now)

    def _check_final_day(
        self,
        ctx: ContractContext,
        day: date,
        bars: list[BarMessage],
        force: bool,
        now: datetime,
    ) -> None:
        key = (ctx.contract.symbol, ctx.contract.expiry)
        limit = ctx.instrument.checks.final_day_change_limit
        marks = _marks_from_rows(self.state.contract_rows(TableName.FINAL_MARKS, key))
        gaps_rows = list(self.state.contract_rows(TableName.KNOWN_GAPS, key))
        mark = final_marks.get(marks, ctx.contract, day)
        gaps = known_gaps.to_domain(
            known_gaps.select(gaps_rows, ctx.contract, day, ctx.schedule),
            ctx.contract,
        )
        if mark is None or not final_is_active(
            final_marks.to_domain((mark,), ctx.contract), gaps, now, ctx.contract, day
        ):
            return
        stored = {
            int(row["ts"]): BarValues.from_row(row)
            for row in self.state.day_rows(ctx.contract.symbol, ctx.contract.expiry, day)
        }
        check_final_day_guard(bars, stored, limit, force)

    def _apply_bars(
        self,
        ctx: ContractContext,
        bars: list[BarMessage],
        now: datetime,
    ) -> write_plan.WritePlan:
        checks = ctx.instrument.checks
        prior = self.state.context_rows(ctx.contract.symbol, ctx.contract.expiry, bars, ctx)
        quality = quality_context.build(prior, bars, ctx)
        results = flag_batch(bars, quality, checks)
        plan = write_plan.WritePlan()
        index = self.state.bar_index(ctx.contract.symbol, ctx.contract.expiry)
        for bar, result in zip(bars, results, strict=True):
            day = write_plan.trade_date(bar.ts, ctx.schedule)
            request = write_plan.ApplyRequest(ctx, bar, result.flags, result.calendar_mismatch, now, day)
            write_plan.apply_one(request, index, plan.updates, plan)
        return plan

    def _reopen_final_days(
        self,
        ctx: ContractContext,
        plan: write_plan.WritePlan,
        now: datetime,
    ) -> None:
        if not plan.changed_days:
            return
        key = (ctx.contract.symbol, ctx.contract.expiry)
        marks = self._marks(plan.updates, key)
        gaps = plan.updates.rows(TableName.KNOWN_GAPS, key, self.state)
        for day in plan.changed_days:
            mark = final_marks.get(marks, ctx.contract, day)
            if mark is not None:
                mark["changed_at"] = now
            known_gaps.fill(gaps, ctx.contract, plan.inserted_by_day.get(day, ()), now)
        plan.updates.put(TableName.FINAL_MARKS, key, list(marks.values()))
        plan.updates.put(TableName.KNOWN_GAPS, key, gaps)

    def _record_batch(
        self,
        plan: write_plan.WritePlan,
        batch: write_plan.BatchRecord,
    ) -> None:
        if batch.record is None:
            raise WriteError(StoreErrorCode.MISSING_FETCH_RECORD, "batch has no fetch record")
        contract = batch.ctx.contract
        plan.updates.append(TableName.FETCH_RECORDS, fetch_records.row(contract, batch.record))
        if not plan.days:
            write_plan.add_empty_day(plan, batch)
        duration = perf_counter_ns() - batch.began
        for day, counts in plan.days.items():
            entry = LoadEntry(
                contract=ContractKey(contract.symbol, contract.expiry),
                fetch_record=batch.record,
                trade_date=day,
                inserted=int(counts["inserted"]),
                corrected=int(counts["corrected"]),
                unchanged=int(counts["unchanged"]),
                flagged=int(counts["flagged"]),
                first_ts=int(counts["first_ts"]),
                last_ts=int(counts["last_ts"]),
                forced=batch.forced,
                duration_ns=duration,
                written_at=batch.now,
            )
            plan.updates.append(TableName.LOAD_LOG, load_log.row(entry))

    def write_result_day(
        self, plan: write_plan.WritePlan, force: bool, generation: int, day: date
    ) -> WriteResult:
        counts = plan.days.get(day)
        if counts is None:
            counts = {"inserted": 0, "corrected": 0, "unchanged": 0, "flagged": 0}
        day_flags = plan.day_flags.get(day, dict.fromkeys(write_plan.FLAG_NAMES, 0))
        return WriteResult(
            schema_version=SCHEMA_VERSION,
            inserted=int(counts["inserted"]),
            corrected=int(counts["corrected"]),
            unchanged=int(counts["unchanged"]),
            flags=FlagCounts(**{name: int(day_flags[name]) for name in write_plan.FLAG_NAMES}),
            calendar_mismatch=plan.day_mismatches.get(day, []),
            forced=force,
            generation=generation,
        )

    def log_applied_write(
        self, applied: AppliedWrite, day: date, result: WriteResult, generation: int
    ) -> None:
        message = applied.message
        record = message.fetch_record
        counts = applied.plan.days.get(day, {"flagged": 0})
        log_event(
            "batch_written",
            caller=record.caller if record else None,
            contract=f"{applied.ctx.contract.symbol} {applied.ctx.contract.expiry}",
            requested_start=record.requested_start if record else None,
            requested_end=record.requested_end if record else None,
            inserted=result.inserted,
            corrected=result.corrected,
            unchanged=result.unchanged,
            flagged=int(counts["flagged"]),
            forced=result.forced,
            generation=generation,
            duration_ns=perf_counter_ns() - applied.began,
        )

    def write_result(self, plan: write_plan.WritePlan, force: bool, generation: int) -> WriteResult:
        return WriteResult(
            schema_version=SCHEMA_VERSION,
            inserted=sum(int(item["inserted"]) for item in plan.days.values()),
            corrected=sum(int(item["corrected"]) for item in plan.days.values()),
            unchanged=sum(int(item["unchanged"]) for item in plan.days.values()),
            flags=FlagCounts(**{name: plan.counts[name] for name in write_plan.FLAG_NAMES}),
            calendar_mismatch=plan.mismatches,
            forced=force,
            generation=generation,
        )

    def log_write(
        self,
        ctx: ContractContext,
        message: WriteBars,
        result: WriteResult,
        updates: StateUpdates,
        began: int,
    ) -> None:
        record = message.fetch_record
        log_event(
            "batch_written",
            caller=record.caller if record else None,
            contract=f"{ctx.contract.symbol} {ctx.contract.expiry}",
            requested_start=record.requested_start if record else None,
            requested_end=record.requested_end if record else None,
            inserted=result.inserted,
            corrected=result.corrected,
            unchanged=result.unchanged,
            flagged=_flag_count(updates),
            forced=result.forced,
            generation=result.generation,
            duration_ns=perf_counter_ns() - began,
        )

    def _record_mark(
        self,
        updates: StateUpdates,
        plan: FinalPlan,
    ) -> dict[tuple[str, str, date], dict[str, object]]:
        key = (plan.ctx.contract.symbol, plan.ctx.contract.expiry)
        marks = self._marks(updates, key)
        gaps = updates.rows(TableName.KNOWN_GAPS, key, self.state)
        if final_marks.get(marks, plan.ctx.contract, plan.day) is None:
            known_gaps.record(gaps, plan.ctx.contract, plan.missing, plan.now)
        final_marks.put(
            marks,
            final_marks.make_row(plan.ctx.contract, plan.day, plan.fetched_at, plan.now),
        )
        updates.put(TableName.FINAL_MARKS, key, list(marks.values()))
        updates.put(TableName.KNOWN_GAPS, key, gaps)
        return marks

    def _marks(
        self, updates: StateUpdates, key: ContractKey
    ) -> dict[tuple[str, str, date], dict[str, object]]:
        rows = updates.rows(TableName.FINAL_MARKS, key, self.state)
        return _marks_from_rows(rows)

    def _mark_final(self, message: MarkFinal) -> MarkFinalResult:
        mark = BatchMark(message.contract, message.trade_date, message.fetch_record)
        applied = self.apply_mark(mark)
        self.commit_state()
        log_mark(applied)
        return applied.result


def _marks_from_rows(
    rows: list[dict[str, object]] | tuple[dict[str, object], ...],
) -> dict[tuple[str, str, date], dict[str, object]]:
    return {(str(row["symbol"]), str(row["expiry"]), row["trade_date"]): row for row in rows}


def _flag_count(updates: StateUpdates) -> int:
    groups = [*updates.bars.values(), *[rows for table in updates.small.values() for rows in table.values()]]
    return sum(1 for group in groups for row in group if row.get("flags"))
