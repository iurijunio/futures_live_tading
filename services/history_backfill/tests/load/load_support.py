from __future__ import annotations

from collections.abc import Callable, MutableMapping, Sequence
from datetime import date, timedelta

from backfill_support import NS_PER_MINUTE, bar, status_day, status_result, write_result
from contracts.bar_store import (
    SCHEMA_VERSION,
    ContractKey,
    MarkFinal,
    MarkFinalResult,
    StatusDay,
    StatusReport,
    StoreError,
    StoreErrorCode,
    WriteBars,
    decode_message,
    encode_message,
)
from contracts.bars import BarMessage
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.calendar import expected_minutes
from domain.expiry import Contract
from domain.registry import Registry
from history_backfill.fetch import FetchOutcome, FetchResult
from msgspec import structs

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
        self.finals: list[MarkFinal] = []
        self.published: list[tuple[str, bytes]] = []

    async def request(self, subject: str, payload: bytes) -> bytes:
        message = decode_message(payload, self.registry)
        if isinstance(message, StatusReport):
            return self._status(message)
        if isinstance(message, WriteBars):
            self.writes.append(message)
            return encode_message(write_result(inserted=len(message.bars)), self.registry)
        if isinstance(message, MarkFinal):
            return self._final(message)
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
        self.finals.append(message)
        day = date.fromisoformat(message.trade_date)
        if day in self.final_errors:
            error = StoreError(SCHEMA_VERSION, StoreErrorCode.STORAGE_FAILURE, "disk full")
            return encode_message(error, self.registry)
        status = DayStatus.FINAL_NO_DATA if day in self.empty_days else DayStatus.FINAL
        self._record_status(message.contract, day, status)
        return encode_message(MarkFinalResult(SCHEMA_VERSION, status), self.registry)

    def _record_status(self, key: ContractKey, day: date, status: DayStatus) -> None:
        pair = (key.symbol, key.expiry)
        days = list(self.statuses.get(pair, ()))
        for index, item in enumerate(days):
            if date.fromisoformat(item.trade_date) == day:
                days[index] = structs.replace(item, status=status)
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
    day = contract.first_minute.date()
    while day <= contract.last_minute.date():
        if expected_minutes(day, schedule):
            days.append(status_day(day, status_for(day)))
        day += timedelta(days=1)
    return tuple(days)
