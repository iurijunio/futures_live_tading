from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from contracts.alerts import AlertKind
from contracts.bar_store import (
    MAX_BARS_PER_BATCH,
    SCHEMA_VERSION,
    ContractKey,
    FetchRecord,
    MarkFinal,
    StatusReport,
    StoreErrorCode,
    WriteBars,
)
from contracts.bars import BarMessage
from contracts.reference import ReferenceData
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

from history_backfill.dependencies import DEPENDENCY_ERRORS
from history_backfill.fetch import DayFetcher, FetchResult
from history_backfill.store import AlertPublisher, StoreClient, StoreReplyError, holds_bars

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


class DayBackfill:
    """Fetches one contract-day, writes its bars and marks it final when allowed."""

    def __init__(
        self,
        fetcher: DayFetcher,
        store: StoreClient,
        alerts: AlertPublisher,
        reference: ReferenceData,
        clock: Callable[[], int],
    ) -> None:
        self.fetcher = fetcher
        self.store = store
        self.alerts = alerts
        self.reference = reference
        self.clock = clock

    async def run(self, contract: Contract, trade_date: date, force: bool = False) -> DayResult:
        schedule, holidays = self._calendar(contract)
        session = expected_minutes(trade_date, schedule)
        day = trade_date.isoformat()
        key = ContractKey(contract.symbol, contract.expiry)
        if holidays.day_kind(trade_date) is CalendarStatus.HOLIDAY_CLOSED or not session:
            log_event("day_skipped", contract=_fields(key), trade_date=day, reason="no_session")
            return DayResult(trade_date, empty=True)  # no session, so no bars can exist for the day
        start, end = to_ns(session[0].start), to_ns(session[-1].end)
        result = await self.fetcher.fetch(contract.symbol, contract.expiry, start, end)
        record = self._fetch_record(result, start, end)
        close = session_close(trade_date, schedule, holidays)
        try:
            if result.outcome.unknown_contract and await self._holds_contract_data(contract):
                await self._report_unknown_contract(key, day)
                return DayResult(trade_date)
            await self._write(key, day, result.bars, record, force)
            reason = self._final_reason(result, close)
            if reason is not None:
                log_event(
                    "day_skipped",
                    contract=_fields(key),
                    trade_date=day,
                    reason=reason,
                )
                return DayResult(trade_date)
            marked = await self.store.mark_final(MarkFinal(SCHEMA_VERSION, key, day, record))
            log_event("day_final", contract=_fields(key), trade_date=day, status=marked.status.value)
            return DayResult(trade_date, marked.status, empty=_answered_empty(result))
        except StoreReplyError as exc:
            await self._report_store_error(key, day, exc)
            return DayResult(trade_date, error=exc.code)

    async def _holds_contract_data(self, contract: Contract) -> bool:
        """True when the store already has bars for the contract, or it is trading now."""
        now = self.clock()
        if to_ns(contract.first_minute) <= now <= to_ns(contract.last_minute):
            return True
        report = await self.store.status(
            StatusReport(
                SCHEMA_VERSION,
                ContractKey(contract.symbol, contract.expiry),
                contract.first_minute.date().isoformat(),
                contract.last_minute.date().isoformat(),
                now,
            )
        )
        return holds_bars(report.days)

    async def _report_unknown_contract(self, key: ContractKey, day: str) -> None:
        """An unknown answer that contradicts the store is a setup fault: the day stays open."""
        detail = (
            "data source does not know the contract, but the store holds its bars or it trades: "
            "check the NinjaTrader instrument and trading hours"
        )
        log_event("day_skipped", contract=_fields(key), trade_date=day, reason="unknown_contract")
        try:
            await self.alerts.send(AlertKind.DAY_NOT_FINAL, key, day, detail, self.clock())
        except (
            DEPENDENCY_ERRORS
        ) as publish_error:  # swallow: the alert log line is written; the day stays open
            log_event(
                "alert_publish_failed",
                kind=AlertKind.DAY_NOT_FINAL.value,
                trade_date=day,
                detail=str(publish_error),
            )

    def _calendar(self, contract: Contract) -> tuple[WeeklySchedule, HolidayTable]:
        group = self.reference.registry.get(contract.symbol).calendar_group
        return self.reference.calendar_groups[group], self.reference.holidays[group]

    async def _write(
        self,
        key: ContractKey,
        day: str,
        bars: Sequence[BarMessage],
        record: FetchRecord,
        force: bool,
    ) -> None:
        for first in range(0, len(bars), MAX_BARS_PER_BATCH):
            batch = list(bars[first : first + MAX_BARS_PER_BATCH])
            await self.store.write(WriteBars(SCHEMA_VERSION, key, record, force, batch))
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
        detail = f"{exc.code.value}: {exc.detail}"
        kind = (
            AlertKind.FINAL_DAY_GUARD if exc.code is StoreErrorCode.FINAL_DAY_GUARD else AlertKind.STORE_ERROR
        )
        log_event(
            kind.value,
            contract=_fields(key),
            trade_date=day,
            code=exc.code.value,
            detail=detail,
        )
        try:
            await self.alerts.send(kind, key, day, detail, self.clock())
        except Exception as publish_error:  # noqa: BLE001 - swallow: alerts optional; store result stands
            log_event(
                "alert_publish_failed",
                kind=kind.value,
                trade_date=day,
                detail=str(publish_error),
            )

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


def _answered_empty(result: FetchResult) -> bool:
    """True when the data source answered with no bars, or does not know the contract at all."""
    outcome = result.outcome
    if outcome.unknown_contract:
        return True
    return outcome.complete and outcome.connected and not result.bars


def _fields(key: ContractKey) -> dict[str, str]:
    return {"symbol": key.symbol, "expiry": key.expiry}
