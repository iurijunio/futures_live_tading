from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from bridge_client import BridgeClient, BridgeClientError, BridgeResponseError
from bridge_client.events import BridgeErrorEvent, BridgeEvent, FeedStatusEvent, SessionLostEvent
from contracts.bars import BarMessage
from contracts.bridge import BridgeErrorCode
from domain.bars import NS_PER_MINUTE
from service_kit.logging import log_event

from history_backfill.config import RetryConfig
from history_backfill.fetch.models import FetchOutcome, FetchResult


def _is_connected(events: Sequence[BridgeEvent]) -> bool:
    return not any(
        (isinstance(item, BridgeErrorEvent) and item.code is BridgeErrorCode.DATA_DISCONNECTED)
        or (isinstance(item, FeedStatusEvent) and not item.status.connected)
        for item in events
    )


def _log_failure(symbol: str, expiry: str, attempt: int, error: Exception) -> bool:
    log_event("history_failed", symbol=symbol, expiry=expiry, attempt=attempt, error=str(error))
    return False  # a failed request means the connection cannot be counted as healthy


def _settled_range(result: FetchResult, start: int, end: int) -> bool:
    outcome = result.outcome
    return outcome.unknown_contract or (outcome.complete and outcome.connected)


def _is_short(bars: Sequence[BarMessage], start: int, end: int) -> bool:
    return bool(bars) and (bars[0].ts > start or bars[-1].ts + NS_PER_MINUTE < end)


class DayFetcher:
    """Fetches one range, retrying with growing waits before giving up."""

    def __init__(
        self,
        client: BridgeClient,
        clock: Callable[[], int],
        sleep: Callable[[float], Awaitable[None]],
        retry: RetryConfig,
    ) -> None:
        self.client = client
        self.clock = clock
        self.sleep = sleep
        self.retry = retry

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self._with_retries(symbol, expiry, start, end, self._settled_day)

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        """A wide request: a complete, connected reply is settled even when it holds no bars."""
        return await self._with_retries(symbol, expiry, start, end, _settled_range)

    async def _with_retries(
        self,
        symbol: str,
        expiry: str,
        start: int,
        end: int,
        settled: Callable[[FetchResult, int, int], bool],
    ) -> FetchResult:
        result = FetchResult((), FetchOutcome(False, False, False, 0, self.clock()))
        wait = self.retry.first_wait
        for attempt in range(1, self.retry.tries + 1):
            if attempt > 1:
                await self.sleep(wait)
                wait *= self.retry.factor
            result = await self._attempt(symbol, expiry, start, end, attempt)
            if settled(result, start, end):
                return result
        return result

    async def _attempt(
        self,
        symbol: str,
        expiry: str,
        start: int,
        end: int,
        attempt: int,
    ) -> FetchResult:
        connected_before = _is_connected(self._drain_events())
        bars: tuple[BarMessage, ...] = ()
        complete = False
        unknown = False
        try:
            bars = await self.client.history(symbol, expiry, start, end)
            complete = True
        except BridgeResponseError as exc:
            if exc.code is BridgeErrorCode.UNKNOWN_CONTRACT:
                # A definite answer from the data source: the contract is not known, so it is final
                # with no data and is never asked again. It is not a fetch failure.
                complete = unknown = True
                log_event("contract_unknown", symbol=symbol, expiry=expiry, detail=exc.detail)
            else:
                connected_before = _log_failure(symbol, expiry, attempt, exc)
        except BridgeClientError as exc:
            connected_before = _log_failure(symbol, expiry, attempt, exc)
        except OSError as exc:
            connected_before = _log_failure(symbol, expiry, attempt, exc)
        connected_after = _is_connected(self._drain_events()) and complete
        outcome = FetchOutcome(
            complete=complete,
            connected_before=connected_before,
            connected_after=connected_after,
            tries=attempt,
            fetched_at=self.clock(),
            unknown_contract=unknown,
        )
        return FetchResult(bars, outcome)

    def _drain_events(self) -> list[BridgeEvent]:
        events: list[BridgeEvent] = []
        while True:
            try:
                event = self.client.events.get_nowait()
            except asyncio.QueueEmpty:
                return events
            if isinstance(event, SessionLostEvent):
                log_event("bridge_session_lost", reconnects=event.reconnects, detail=event.detail)
            events.append(event)

    @staticmethod
    def _settled_day(result: FetchResult, start: int, end: int) -> bool:
        outcome = result.outcome
        if outcome.unknown_contract:
            return True  # a definite answer: retrying the same question cannot change it
        return (
            outcome.complete
            and outcome.connected
            and bool(result.bars)
            and not _is_short(result.bars, start, end)
        )
