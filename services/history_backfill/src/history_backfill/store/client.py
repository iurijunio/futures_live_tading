from __future__ import annotations

from datetime import date, timedelta
from typing import Protocol, cast

import msgspec
from contracts.bar_store import (
    SCHEMA_VERSION,
    CommitBatch,
    CommitBatchResult,
    MarkFinal,
    MarkFinalResult,
    StageBars,
    StageBarsResult,
    StatusDay,
    StatusReport,
    StatusReportResult,
    StoreError,
    StoreMessage,
    WriteBars,
    WriteResult,
    decode_message,
    encode_message,
)
from contracts.subjects import BAR_STORE_BATCH, BAR_STORE_MARK_FINAL, BAR_STORE_STATUS, BAR_STORE_WRITE
from domain.registry import Registry

from history_backfill.store.errors import (
    STORE_TRANSPORT_ERRORS,
    StoreReplyError,
    StoreUnreachableError,
    UnexpectedReplyError,
)


class Bus(Protocol):
    async def request(self, subject: str, payload: bytes) -> bytes: ...


class StoreClient:
    """Encodes requests with `contracts` and follows status paging to the last day."""

    def __init__(self, bus: Bus, registry: Registry) -> None:
        self.bus = bus
        self.registry = registry

    async def write(self, message: WriteBars) -> WriteResult:
        return await self._request(BAR_STORE_WRITE, message, WriteResult)

    async def mark_final(self, message: MarkFinal) -> MarkFinalResult:
        return await self._request(BAR_STORE_MARK_FINAL, message, MarkFinalResult)

    async def stage_bars(self, message: StageBars) -> StageBarsResult:
        return await self._request(BAR_STORE_BATCH, message, StageBarsResult)

    async def commit_batch(self, message: CommitBatch) -> CommitBatchResult:
        return await self._request(BAR_STORE_BATCH, message, CommitBatchResult)

    async def status(self, message: StatusReport) -> StatusReportResult:
        first = date.fromisoformat(message.first_trade_date)
        last = date.fromisoformat(message.last_trade_date)
        days: list[StatusDay] = []
        current = first
        while current <= last:
            page = await self._page(message, current)
            if not page.days:
                current += timedelta(days=1)
                continue
            days.extend(page.days)
            current = date.fromisoformat(page.days[-1].trade_date) + timedelta(days=1)
        return StatusReportResult(schema_version=SCHEMA_VERSION, days=days)

    async def _page(self, message: StatusReport, first: date) -> StatusReportResult:
        request = msgspec.structs.replace(message, first_trade_date=first.isoformat())
        return await self._request(BAR_STORE_STATUS, request, StatusReportResult)

    async def _request[T: StoreMessage](
        self,
        subject: str,
        message: StoreMessage,
        expected: type[T],
    ) -> T:
        try:
            payload = await self.bus.request(subject, encode_message(message, self.registry))
        except STORE_TRANSPORT_ERRORS as exc:
            raise StoreUnreachableError(str(exc)) from exc
        reply = decode_message(payload, self.registry)
        reply_type = type(reply).__struct_config__.tag
        if isinstance(reply, StoreError):
            raise StoreReplyError(reply.code, reply.detail)
        if not isinstance(reply, expected):
            raise UnexpectedReplyError(subject, reply_type)
        return cast(T, reply)
