from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from queue import Queue
from threading import Thread
from time import perf_counter_ns

from contracts.bar_files import TableName
from contracts.bar_store import (
    ContractKey,
    FlagCounts,
    MarkFinal,
    MarkFinalResult,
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
from bar_store.batch_write.errors import WriteError, from_reject
from bar_store.batch_write.models import BarValues, ContractContext, FetchTime, LoadEntry
from bar_store.batch_write.resolve import contract as resolve_contract
from bar_store.batch_write.state import StateUpdates, TableState
from bar_store.storage import BarStore

Work = tuple[Future, Callable[[], object]]
Clock = Callable[[], datetime]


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

    def _submit(self, work: Callable[[], object]) -> object:
        if self._thread is None:
            raise RuntimeError("the batch writer is not started")
        future: Future = Future()
        self._queue.put((future, work))
        return future.result()

    def _run(self) -> None:
        while (work := self._queue.get()) is not None:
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
            updated = self.state.staged(plan.updates)
            manifest = self.store.commit(
                updated.to_updates(),
                replace_bar_groups=False,
                bar_replacements=updated.corrections,
            )
            if updated.corrections:
                self.state = TableState.load(self.store)
            else:
                updated.set_insert_paths(manifest.generation)
                self.state = updated
            generation = manifest.generation
        else:
            generation = self.store.current().generation
        result = self._write_result(plan, message.force, generation)
        self._log_write(ctx, message, result, plan.updates, began)
        return result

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
        limit = ctx.instrument.checks.final_day_change_limit
        for day, bars in groups.items():
            mark = final_marks.get(self._marks(StateUpdates()), ctx.contract, day)
            gaps = known_gaps.to_domain(
                known_gaps.select(
                    self.state.small_rows(TableName.KNOWN_GAPS), ctx.contract, day, ctx.schedule
                ),
                ctx.contract,
            )
            if mark is None or not final_is_active(
                final_marks.to_domain((mark,), ctx.contract), gaps, now, ctx.contract, day
            ):
                continue
            stored = {
                int(row["ts"]): BarValues.from_row(row)
                for row in self.state.day_rows(ctx.contract.symbol, ctx.contract.expiry, day)
            }
            check_final_day_guard(bars, stored, limit, message.force)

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
            request = write_plan.ApplyRequest(ctx, bar, result.flags, result.calendar_mismatch, now)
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
        marks = self._marks(plan.updates)
        gaps = plan.updates.replaced.get(TableName.KNOWN_GAPS)
        if gaps is None:
            gaps = self.state.small_rows(TableName.KNOWN_GAPS)
        for day in plan.changed_days:
            mark = final_marks.get(marks, ctx.contract, day)
            if mark is not None:
                mark["changed_at"] = now
            inserted = [
                item for ts, item in plan.inserted.items() if write_plan.trade_date(ts, ctx.schedule) == day
            ]
            known_gaps.fill(gaps, ctx.contract, inserted, now)
        plan.updates.replace(TableName.FINAL_MARKS, list(marks.values()))
        plan.updates.replace(TableName.KNOWN_GAPS, gaps)

    def _record_batch(
        self,
        plan: write_plan.WritePlan,
        batch: write_plan.BatchRecord,
    ) -> None:
        if batch.record is None:
            raise WriteError(StoreErrorCode.MISSING_FETCH_RECORD, "batch has no fetch record")
        contract = batch.ctx.contract
        fetch_records.append(
            plan.updates.appended.setdefault(TableName.FETCH_RECORDS, []), contract, batch.record
        )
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
            load_log.append(plan.updates.appended.setdefault(TableName.LOAD_LOG, []), entry)

    def _write_result(self, plan: write_plan.WritePlan, force: bool, generation: int) -> WriteResult:
        return WriteResult(
            schema_version=1,
            inserted=sum(int(item["inserted"]) for item in plan.days.values()),
            corrected=sum(int(item["corrected"]) for item in plan.days.values()),
            unchanged=sum(int(item["unchanged"]) for item in plan.days.values()),
            flags=FlagCounts(**{name: plan.counts[name] for name in write_plan.FLAG_NAMES}),
            calendar_mismatch=plan.mismatches,
            forced=force,
            generation=generation,
        )

    def _log_write(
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
        marks = self._marks(updates)
        gaps = updates.replaced.get(TableName.KNOWN_GAPS)
        if gaps is None:
            gaps = self.state.small_rows(TableName.KNOWN_GAPS)
        if final_marks.get(marks, plan.ctx.contract, plan.day) is None:
            known_gaps.record(gaps, plan.ctx.contract, plan.missing, plan.now)
        final_marks.put(
            marks,
            final_marks.make_row(plan.ctx.contract, plan.day, plan.fetched_at, plan.now),
        )
        updates.replace(TableName.FINAL_MARKS, list(marks.values()))
        updates.replace(TableName.KNOWN_GAPS, gaps)
        return marks

    def _marks(self, updates: StateUpdates) -> dict[tuple[str, str, date], dict[str, object]]:
        rows = updates.replaced.get(TableName.FINAL_MARKS)
        if rows is None:
            rows = self.state.small_rows(TableName.FINAL_MARKS)
        return {(str(row["symbol"]), str(row["expiry"]), row["trade_date"]): row for row in rows}

    def _mark_final(self, message: MarkFinal) -> MarkFinalResult:
        began = perf_counter_ns()
        now = self.clock()
        ctx = resolve_contract(self.reference, message.contract.symbol, message.contract.expiry)
        day = _final_day(message)
        fetched = bar_datetime(message.fetch_record.fetched_at)
        try:
            check_final_before_close(day, fetched, ctx.schedule)
        except BatchRejectError as exc:
            raise from_reject(exc) from exc
        updates = StateUpdates()
        log = updates.appended.setdefault(TableName.FETCH_RECORDS, [])
        fetch_records.append(log, ctx.contract, message.fetch_record)
        staged = self.state.staged(updates)
        facts = day_rules.facts(ctx, day, staged)
        plan = FinalPlan(
            ctx,
            day,
            message.fetch_record.fetched_at,
            day_rules.missing_ranges(ctx, day, facts, now),
            now,
        )
        marks = self._record_mark(updates, plan)
        updated = self.state.staged(updates)
        self.store.commit(updated.to_updates(), replace_bar_groups=False)
        self.state = updated
        facts = replace(
            facts,
            final=final_marks.to_domain((marks[final_marks.key(ctx.contract, day)],), ctx.contract),
        )
        report = build_day_report(day_rules.request(ctx, day, facts, now))
        _log_mark(ctx, day, report.status.value, began)
        return MarkFinalResult(schema_version=1, status=report.status)


def _flag_count(updates: StateUpdates) -> int:
    rows = [*updates.bars.values(), *updates.replacements.values()]
    return sum(1 for group in rows for row in group if row["flags"])


def _log_mark(ctx: ContractContext, day: date, status: str, began: int) -> None:
    log_event(
        "final_marked",
        contract=f"{ctx.contract.symbol} {ctx.contract.expiry}",
        trade_date=day.isoformat(),
        status=status,
        duration_ns=perf_counter_ns() - began,
    )


def _final_day(message: MarkFinal) -> date:
    try:
        return date.fromisoformat(message.trade_date)
    except ValueError as exc:
        raise WriteError(StoreErrorCode.INVALID_BAR, f"invalid trade date {message.trade_date!r}") from exc
