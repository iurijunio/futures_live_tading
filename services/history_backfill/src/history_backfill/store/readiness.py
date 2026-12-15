from __future__ import annotations

from collections.abc import Awaitable, Callable

from service_kit.logging import log_event

from history_backfill.config import RetryConfig
from history_backfill.dependencies import log_unexpected_error
from history_backfill.store.errors import StoreUnreachableError

Probe = Callable[[], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]


def wait_schedule(retry: RetryConfig) -> list[float]:
    """The waits between tries: the configured growth, then the longest wait repeated for good.

    The first `tries` waits follow `retry`; after that the longest one is kept, so a store that
    starts late is still reached without a second configured limit.
    """
    waits = [retry.first_wait * retry.factor**attempt for attempt in range(retry.tries)]
    return waits or [retry.first_wait]


async def wait_until_answering(
    probe: Probe,
    retry: RetryConfig,
    sleep: Sleep,
    stop: Callable[[], bool],
    on_first_failure: Callable[[str], Awaitable[None]],
) -> bool:
    """Calls `probe` until the store answers, logging each try. False only when `stop` ends the wait.

    `on_first_failure` runs once, with the error text, so the outage is alerted a single time.
    """
    waits = wait_schedule(retry)
    attempt = 0
    while not stop():
        attempt += 1
        try:
            await probe()
        except StoreUnreachableError as exc:
            if attempt == 1:
                await on_first_failure(str(exc))
            wait = waits[min(attempt - 1, len(waits) - 1)]
            log_event("store_not_answering", attempt=attempt, wait_seconds=wait, error=str(exc))
            await sleep(wait)
            continue
        except Exception as exc:  # noqa: BLE001 - logged with traceback, never retried silently
            log_unexpected_error("store_wait", exc)
            return False
        log_event("store_answering", attempt=attempt)
        return True
    return False
