from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from service_kit.logging import log_event

from history_backfill.config import RetryConfig
from history_backfill.dependencies import log_unexpected_error
from history_backfill.store.errors import StoreUnreachableError

Probe = Callable[[], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]
OnFailure = Callable[[str], Awaitable[None]]
OnFatal = Callable[[Exception], Awaitable[bool]]


class WaitResult(StrEnum):
    """Why a dependency wait ended, so a setup fault is not mistaken for a stop."""

    ANSWERED = "answered"
    STOPPED = "stopped"
    FATAL = "fatal"


@dataclass(frozen=True, slots=True)
class WaitContext:
    retry: RetryConfig
    sleep: Sleep
    stop: Callable[[], bool]
    on_first_failure: OnFailure
    dependency: str = "store"
    retryable: type[Exception] = StoreUnreachableError
    on_fatal: OnFatal | None = None


def wait_schedule(retry: RetryConfig) -> list[float]:
    """The waits between tries: the configured growth, then the longest wait repeated for good.

    The first `tries` waits follow `retry`; after that the longest one is kept, so a store that
    starts late is still reached without a second configured limit.
    """
    waits = [retry.first_wait * retry.factor**attempt for attempt in range(retry.tries)]
    return waits or [retry.first_wait]


async def wait_for_dependency(probe: Probe, context: WaitContext) -> WaitResult:
    """Calls `probe` until the dependency answers, logging each try.

    The first retryable failure runs `on_first_failure`, so an outage is alerted a single time.
    Any other failure calls `on_fatal` and stops the wait, or is logged with a traceback and stops it.
    """
    waits = wait_schedule(context.retry)
    attempt = 0
    while not context.stop():
        attempt += 1
        try:
            await probe()
        except context.retryable as exc:
            if attempt == 1:
                await context.on_first_failure(str(exc))
            wait = waits[min(attempt - 1, len(waits) - 1)]
            log_event(
                f"{context.dependency}_not_answering",
                attempt=attempt,
                wait_seconds=wait,
                error=str(exc),
            )
            await context.sleep(wait)
            continue
        except Exception as exc:  # noqa: BLE001 - logged with traceback, never retried silently
            if context.on_fatal is not None and await context.on_fatal(exc):
                return WaitResult.FATAL
            log_unexpected_error(f"{context.dependency}_wait", exc)
            return WaitResult.FATAL
        log_event(f"{context.dependency}_answering", attempt=attempt)
        return WaitResult.ANSWERED
    return WaitResult.STOPPED
