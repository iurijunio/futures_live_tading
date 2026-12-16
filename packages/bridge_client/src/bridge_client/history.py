import asyncio
from dataclasses import dataclass, field

from contracts.bars import BarMessage, validate_bar
from contracts.bridge import BridgeErrorCode, HistoryChunk, HistoryEnd
from contracts.errors import InvalidBarError, UnknownSchemaVersionError
from domain.registry import Registry

from bridge_client.errors import (
    BridgeClientError,
    BridgeResponseError,
    HistoryIncompleteError,
)

HistoryFuture = asyncio.Future[tuple[BarMessage, ...]]


@dataclass(slots=True)
class _Pending:
    future: HistoryFuture
    bars: list[BarMessage] = field(default_factory=list)
    chunks: int = 0


class HistoryTracker:
    """Collects chunked history replies and completes one request per id."""

    def __init__(self, registry: Registry) -> None:
        self.registry = registry
        self._pending: dict[int, _Pending] = {}
        self.last_chunk_count = 0

    def start(self, request_id: int) -> HistoryFuture:
        if request_id in self._pending:
            raise HistoryIncompleteError(request_id, "request id already in use")
        future: HistoryFuture = asyncio.get_running_loop().create_future()
        self._pending[request_id] = _Pending(future)
        return future

    def discard(self, request_id: int) -> None:
        self._pending.pop(request_id, None)

    def chunk_count(self, request_id: int) -> int:
        pending = self._pending.get(request_id)
        return 0 if pending is None else pending.chunks

    def add_chunk(self, chunk: HistoryChunk) -> HistoryIncompleteError | None:
        pending = self._pending.get(chunk.request_id)
        if pending is None:
            return HistoryIncompleteError(chunk.request_id, "chunk for an unknown request")
        try:
            for bar in chunk.bars:
                validate_bar(bar, self.registry)
        except (InvalidBarError, UnknownSchemaVersionError) as exc:
            error = HistoryIncompleteError(chunk.request_id, f"invalid bar: {exc}")
            self._complete_error(chunk.request_id, error)
            return error
        pending.bars.extend(chunk.bars)
        pending.chunks += 1
        return None

    def finish(self, end: HistoryEnd) -> HistoryIncompleteError | None:
        pending = self._pending.pop(end.request_id, None)
        if pending is None:
            return HistoryIncompleteError(end.request_id, "end marker for an unknown request")
        self.last_chunk_count = pending.chunks
        bars = tuple(sorted(pending.bars, key=lambda bar: bar.ts))
        error = self._check(end, bars)
        if error is None:
            pending.future.set_result(bars)
        else:
            pending.future.set_exception(error)
        return error

    def fail(self, request_id: int, code: BridgeErrorCode, detail: str) -> None:
        self._complete_error(
            request_id,
            BridgeResponseError(request_id, code, detail),
        )

    def fail_all(self, error: BridgeClientError) -> None:
        for request_id in list(self._pending):
            self._complete_error(request_id, error)

    def _check(self, end: HistoryEnd, bars: tuple[BarMessage, ...]) -> HistoryIncompleteError | None:
        if end.count != len(bars):
            return HistoryIncompleteError(
                end.request_id, f"declared {end.count} bars but received {len(bars)}"
            )
        if not bars:
            if end.first_ts is not None or end.last_ts is not None:
                return HistoryIncompleteError(end.request_id, "empty reply carries a bar time")
            return None
        if end.first_ts != bars[0].ts or end.last_ts != bars[-1].ts:
            return HistoryIncompleteError(end.request_id, "end marker does not match the bars")
        return None

    def _complete_error(self, request_id: int, error: BridgeClientError) -> None:
        pending = self._pending.pop(request_id, None)
        if pending is not None and not pending.future.done():
            pending.future.set_exception(error)
