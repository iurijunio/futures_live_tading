from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from contracts.alerts import AlertKind
from contracts.bar_store import (
    MAX_BARS_PER_BATCH,
    SCHEMA_VERSION,
    BatchDayKey,
    BatchDayResult,
    BatchMark,
    CommitBatch,
    ContractKey,
    FetchRecord,
    MarkFinal,
    StageBars,
    StatusReport,
    StoreErrorCode,
    WriteBars,
)
from contracts.bars import BarMessage
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import (
    CalendarStatus,
    HolidayTable,
    WeeklySchedule,
    expected_minutes,
    session_close,
)
from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.fetch import DayFetcher, FetchResult
from history_backfill.holes import HoleTracker
from history_backfill.store import AlertPublisher, StoreClient, StoreReplyError, holds_bars
from history_backfill.windows import ContractWindow

# Days the daily update never retries: not traded, not closed yet, or without a calendar that can settle.
NOT_SETTLABLE_STATUSES = frozenset(
    {
        DayStatus.CLOSED,
        DayStatus.EXPIRED,
        DayStatus.IN_PROGRESS,
        DayStatus.UNKNOWN_CALENDAR,
        DayStatus.UNVERIFIED_CALENDAR,
    }
)

CALLER = "history_backfill"
CONNECTION = "provider"


@dataclass(frozen=True, slots=True)
class DayResult:
    """The store's final status, or the store error code that stopped the day.

    `empty` means the day has no bars at the source: its session is closed, the source answered with
    no bars after a complete fetch, or it does not know the contract.
    """

    trade_date: date
    status: DayStatus | None = None
    error: StoreErrorCode | None = None
    empty: bool = False
    has_bars: bool = False  # the day's bars were stored or already present
    fault: bool = False  # stored bars contradict the source: a definite setup fault
    reported: bool = False  # an alert for this day was already published by the run that produced it


@dataclass(frozen=True, slots=True)
class DayInput:
    trade_date: date
    result: FetchResult
    span: tuple[int, int]


@dataclass(slots=True)
class _DayInfo:
    index: int
    item: DayInput
    bars: tuple[BarMessage, ...]
    filtered: FetchResult
    reason: str | None


@dataclass(slots=True)
class _BatchContext:
    key: ContractKey
    schedule: WeeklySchedule
    holidays: HolidayTable
    batch_id: str
    staged: set[int]
    mark_days: set[int]
    marks: list[BatchMark]
    info: dict[int, _DayInfo]
    unknown_state: tuple[bool, bool] | None = None


class DayBackfill:
    """Fetches one contract-day, writes its bars and marks it final when allowed."""

    def __init__(
        self,
        fetcher: DayFetcher,
        store: StoreClient,
        alerts: AlertPublisher,
        windows: ContractWindow,
        clock: Callable[[], int],
    ) -> None:
        self.fetcher = fetcher
        self.store = store
        self.alerts = alerts
        self.windows = windows
        self.clock = clock
        self._unknown_alerted: set[ContractKey] = set()
        self._unknown_held_alerted: set[ContractKey] = set()
        self.holes = HoleTracker()

    async def run(self, contract: Contract, trade_date: date) -> DayResult:
        schedule, holidays = self._calendar(contract)
        session = expected_minutes(trade_date, schedule)
        day = trade_date.isoformat()
        key = ContractKey(contract.symbol, contract.expiry)
        if holidays.day_kind(trade_date) is CalendarStatus.HOLIDAY_CLOSED or not session:
            log_event("day_skipped", contract=_fields(key), trade_date=day, reason="no_session")
            return DayResult(trade_date, empty=True)  # no session, so no bars can exist for the day
        start, end = to_ns(session[0].start), to_ns(session[-1].end)
        result = await self.fetcher.fetch(contract.symbol, contract.expiry, start, end)
        return await self.settle(contract, trade_date, result, (start, end))

    async def retry_hole(self, contract: Contract, trade_date: date) -> DayResult:
        """Asks a known hole again; an empty answer changes nothing, bars are written and marked."""
        schedule, holidays = self._calendar(contract)
        session = expected_minutes(trade_date, schedule)
        if holidays.day_kind(trade_date) is CalendarStatus.HOLIDAY_CLOSED or not session:
            return DayResult(trade_date, empty=True)
        start, end = to_ns(session[0].start), to_ns(session[-1].end)
        result = await self.fetcher.fetch_range(contract.symbol, contract.expiry, start, end)
        if not result.bars:
            return DayResult(trade_date, empty=True)
        return await self.settle(contract, trade_date, result, (start, end))

    async def settle(
        self,
        contract: Contract,
        trade_date: date,
        result: FetchResult,
        span: tuple[int, int],
    ) -> DayResult:
        """Writes bars from a fetch covering `span`, then marks the day when allowed."""
        schedule, holidays = self._calendar(contract)
        day = trade_date.isoformat()
        key = ContractKey(contract.symbol, contract.expiry)
        record = self._fetch_record(result, *span)
        close = session_close(trade_date, schedule, holidays)
        try:
            if result.outcome.unknown_contract:
                held, trading = await self._unknown_contract_state(contract)
                if held or trading:
                    await self._report_unknown_contract(key, day, held)
                    return DayResult(
                        trade_date,
                        fault=held and trading,
                        reported=True,
                    )
            bars, dropped = _filter_life(contract, result.bars)
            if dropped:
                _log_left_out(key, day, dropped)
            filtered = FetchResult(bars, result.outcome)
            await self._write(key, day, bars, record)
            reason = self._final_reason(result, close)
            if reason is not None:
                log_event("day_skipped", contract=_fields(key), trade_date=day, reason=reason)
                return DayResult(trade_date, has_bars=bool(bars))
            marked = await self.store.mark_final(MarkFinal(SCHEMA_VERSION, key, day, record))
            log_event("day_final", contract=_fields(key), trade_date=day, status=marked.status.value)
            return DayResult(trade_date, marked.status, empty=_answered_empty(filtered), has_bars=bool(bars))
        except StoreReplyError as exc:
            await self._report_store_error(key, day, exc)
            return DayResult(trade_date, error=exc.code)

    async def settle_many(self, contract: Contract, days: Sequence[DayInput]) -> list[DayResult]:
        """Stores all days of one request in one commit, reporting each day on its own."""
        results: list[DayResult | None] = [None] * len(days)
        schedule, holidays = self._calendar(contract)
        context = _BatchContext(
            ContractKey(contract.symbol, contract.expiry),
            schedule,
            holidays,
            uuid.uuid4().hex,
            set(),
            set(),
            [],
            {},
        )
        for index, item in enumerate(days):
            if await self._prepare_day(contract, context, index, item, results):
                break
        if context.staged or context.marks:
            staged_keys = [
                BatchDayKey(context.key, context.info[index].item.trade_date.isoformat())
                for index in sorted(context.staged)
            ]
            try:
                reply = await self.store.commit_batch(
                    CommitBatch(SCHEMA_VERSION, context.batch_id, staged_keys, context.marks)
                )
            except StoreReplyError as exc:
                if exc.code is not StoreErrorCode.UNKNOWN_BATCH:
                    raise
                await self._drop_unknown_batch(context, results, exc)
            else:
                by_day = {entry.trade_date: entry for entry in reply.days}
                for index, info in context.info.items():
                    if index in context.staged or index in context.mark_days:
                        results[index] = await self._finish_day(context, info, by_day)
        for index, item in enumerate(days):
            if results[index] is None:
                results[index] = self._finish_without_store(context, index, item)
        return [result for result in results if result is not None]

    async def _prepare_day(
        self,
        contract: Contract,
        context: _BatchContext,
        index: int,
        item: DayInput,
        results: list[DayResult | None],
    ) -> bool:
        day_str = item.trade_date.isoformat()
        record = self._fetch_record(item.result, *item.span)
        if item.result.outcome.unknown_contract:
            if context.unknown_state is None:
                context.unknown_state = await self._unknown_contract_state(contract)
            held, trading = context.unknown_state
            if held or trading:
                await self._report_unknown_contract(context.key, day_str, held)
                results[index] = DayResult(
                    item.trade_date,
                    fault=held and trading,
                    reported=True,
                )
                return True
        bars, dropped = _filter_life(contract, item.result.bars)
        if dropped:
            _log_left_out(context.key, day_str, dropped)
        filtered = FetchResult(bars, item.result.outcome)
        close = session_close(item.trade_date, context.schedule, context.holidays)
        reason = self._final_reason(item.result, close)
        context.info[index] = _DayInfo(index, item, bars, filtered, reason)
        if bars:
            message = StageBars(
                SCHEMA_VERSION, context.batch_id, day_str, context.key, record, False, list(bars)
            )
            await self.store.stage_bars(message)
            context.staged.add(index)
        if reason is None:
            context.marks.append(BatchMark(context.key, day_str, record))
            context.mark_days.add(index)
        return False

    async def _drop_unknown_batch(
        self,
        context: _BatchContext,
        results: list[DayResult | None],
        exc: StoreReplyError,
    ) -> None:
        for index in sorted(context.staged | context.mark_days):
            info = context.info.get(index)
            if info is None:
                continue
            day_str = info.item.trade_date.isoformat()
            log_event(
                "batch_unknown",
                contract=_fields(context.key),
                trade_date=day_str,
                batch_id=context.batch_id,
                code=exc.code.value,
                detail=exc.detail,
            )
            await self._report_store_failure(context.key, day_str, exc.code, exc.detail)
            results[index] = DayResult(info.item.trade_date, error=exc.code)

    async def _finish_day(
        self, context: _BatchContext, info: _DayInfo, by_day: dict[str, BatchDayResult]
    ) -> DayResult:
        day_str = info.item.trade_date.isoformat()
        entry = by_day.get(day_str)
        if entry is None:
            raise StoreReplyError(StoreErrorCode.STORAGE_FAILURE, f"no store result for {day_str}")
        was_staged = info.index in context.staged
        counts = entry.inserted + entry.corrected + entry.unchanged
        has_bars = was_staged and counts > 0
        if entry.error_code is not None:
            if (was_staged and counts > 0) or not was_staged:
                log_event(
                    "day_written", contract=_fields(context.key), trade_date=day_str, bars=len(info.bars)
                )
            await self._report_store_failure(context.key, day_str, entry.error_code, entry.error_detail or "")
            return DayResult(info.item.trade_date, error=entry.error_code, has_bars=has_bars)
        log_event("day_written", contract=_fields(context.key), trade_date=day_str, bars=len(info.bars))
        if info.reason is not None:
            log_event("day_skipped", contract=_fields(context.key), trade_date=day_str, reason=info.reason)
            return DayResult(info.item.trade_date)
        if entry.status is not None:
            log_event(
                "day_final", contract=_fields(context.key), trade_date=day_str, status=entry.status.value
            )
        return DayResult(
            info.item.trade_date,
            entry.status,
            empty=_answered_empty(info.filtered),
            has_bars=has_bars,
        )

    def _finish_without_store(self, context: _BatchContext, index: int, item: DayInput) -> DayResult:
        info = context.info.get(index)
        if info is None:
            return DayResult(item.trade_date)
        day_str = item.trade_date.isoformat()
        log_event("day_written", contract=_fields(context.key), trade_date=day_str, bars=len(info.bars))
        if info.reason is not None:
            log_event("day_skipped", contract=_fields(context.key), trade_date=day_str, reason=info.reason)
        return DayResult(item.trade_date, empty=_answered_empty(info.filtered))

    async def pending_before(self, contract: Contract, day: date) -> list[date]:
        """Closed days before `day` that the store reports as not final, newest first.

        The store only reports days it has touched. The search starts at the last day it reports, so a
        day that failed and was written as not final comes back here; a day never touched is not
        guessed at. No look-back length is assumed.
        """
        key = ContractKey(contract.symbol, contract.expiry)
        last = day - timedelta(days=1)
        report = await self.store.status(
            StatusReport(SCHEMA_VERSION, key, self.store_first_day(contract), last.isoformat(), self.clock())
        )
        pending = [
            date.fromisoformat(item.trade_date)
            for item in report.days
            if not item.final and item.status not in NOT_SETTLABLE_STATUSES
        ]
        return sorted(pending, reverse=True)

    def store_first_day(self, contract: Contract) -> str:
        """The earliest day the store can hold for the contract: the day it was first listed.

        No bars can exist before the contract was listed, so this is a calendar fact, not a look-back.
        """
        return contract.active_from.date().isoformat()

    def _trading_now(self, contract: Contract) -> bool:
        return to_ns(contract.active_from) <= self.clock() <= to_ns(contract.last_minute)

    async def _unknown_contract_state(self, contract: Contract) -> tuple[bool, bool]:
        """Return whether the store holds the contract's bars and whether it trades now."""
        report = await self.store.status(
            StatusReport(
                SCHEMA_VERSION,
                ContractKey(contract.symbol, contract.expiry),
                self.store_first_day(contract),
                contract.last_minute.date().isoformat(),
                self.clock(),
            )
        )
        return holds_bars(report.days), self._trading_now(contract)

    async def _report_unknown_contract(self, key: ContractKey, day: str, held: bool) -> None:
        """Log an unknown contract every time; alert at most once per contract per service start."""
        log_event("day_skipped", contract=_fields(key), trade_date=day, reason="unknown_contract")
        if not self._should_alert_unknown(key, held):
            return
        detail = (
            "data source does not know the contract, but the store holds its bars or it trades: "
            "check the NinjaTrader instrument and trading hours"
        )
        await self.alerts.send_or_log(AlertKind.DAY_NOT_FINAL, key, day, detail, self.clock())

    def _should_alert_unknown(self, key: ContractKey, held: bool) -> bool:
        if held:
            if key in self._unknown_held_alerted:
                return False
            self._unknown_held_alerted.add(key)
            self._unknown_alerted.add(key)
            return True
        if key in self._unknown_alerted:
            return False
        self._unknown_alerted.add(key)
        return True

    def _calendar(self, contract: Contract) -> tuple[WeeklySchedule, HolidayTable]:
        reference = self.windows.reference
        group = reference.registry.get(contract.symbol).calendar_group
        return reference.calendar_groups[group], reference.holidays[group]

    async def _write(
        self,
        key: ContractKey,
        day: str,
        bars: Sequence[BarMessage],
        record: FetchRecord,
    ) -> None:
        for first in range(0, len(bars), MAX_BARS_PER_BATCH):
            batch = list(bars[first : first + MAX_BARS_PER_BATCH])
            await self.store.write(WriteBars(SCHEMA_VERSION, key, record, False, batch))
        log_event("day_written", contract=_fields(key), trade_date=day, bars=len(bars))

    def _final_reason(self, result: FetchResult, close: datetime | None) -> str | None:
        if close is None:
            return "no_session"
        if self.clock() < to_ns(close):
            return "session_open"
        if result.outcome.fetched_at < to_ns(close):
            return "fetch_before_close"
        if not result.outcome.complete:
            return "fetch_incomplete"
        if not result.outcome.connected:
            return "fetch_disconnected"
        return None

    async def _report_store_error(self, key: ContractKey, day: str, exc: StoreReplyError) -> None:
        await self._report_store_failure(key, day, exc.code, exc.detail)

    async def _report_store_failure(
        self, key: ContractKey, day: str, code: StoreErrorCode, code_detail: str
    ) -> None:
        detail = f"{code.value}: {code_detail}"
        kind = AlertKind.FINAL_DAY_GUARD if code is StoreErrorCode.FINAL_DAY_GUARD else AlertKind.STORE_ERROR
        log_event(
            kind.value,
            contract=_fields(key),
            trade_date=day,
            code=code.value,
            detail=detail,
        )
        await self.alerts.send_or_log(kind, key, day, detail, self.clock())

    @staticmethod
    def _fetch_record(result: FetchResult, start: int, end: int) -> FetchRecord:
        outcome = result.outcome
        return FetchRecord(
            caller=CALLER,
            requested_start=start,
            requested_end=end,
            connection=CONNECTION,
            connected_before=outcome.connected_before,
            connected_after=outcome.connected_after,
            complete=outcome.complete,
            fetched_at=outcome.fetched_at,
        )


def _filter_life(
    contract: Contract, bars: Sequence[BarMessage]
) -> tuple[tuple[BarMessage, ...], tuple[BarMessage, ...]]:
    last = to_ns(contract.last_minute)
    kept = tuple(bar for bar in bars if bar.ts <= last)
    dropped = tuple(bar for bar in bars if bar.ts > last)
    return kept, dropped


def _log_left_out(key: ContractKey, day: str, dropped: Sequence[BarMessage]) -> None:
    log_event(
        "bars_left_out",
        contract=_fields(key),
        trade_date=day,
        count=len(dropped),
        first_ts=dropped[0].ts,
        reason="after_contract_expiry",
    )


def _answered_empty(result: FetchResult) -> bool:
    """True when the data source answered with no bars, or does not know the contract at all."""
    outcome = result.outcome
    if outcome.unknown_contract:
        return True
    return outcome.complete and outcome.connected and not result.bars


def _fields(key: ContractKey) -> dict[str, str]:
    return {"symbol": key.symbol, "expiry": key.expiry}
