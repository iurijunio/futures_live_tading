from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from contracts.alerts import AlertKind
from contracts.bar_store import ContractKey

from history_backfill.fetch import DayFetcher, FetchOutcome, FetchResult
from history_backfill.store import AlertPublisher


@dataclass(frozen=True, slots=True)
class AlertReporter:
    """One alert is one JSON log line and one versioned NATS message."""

    alerts: AlertPublisher
    clock: Callable[[], int]

    async def send(self, kind: AlertKind, key: ContractKey | None, day: str | None, detail: str) -> None:
        await self.alerts.send_or_log(kind, key, day, detail, self.clock())


def _is_good_answer(outcome: FetchOutcome) -> bool:
    return outcome.unknown_contract or (outcome.complete and outcome.connected)


class FetchObserver:
    """Reads the fetch outcome that `DayFetcher` hides behind its retries."""

    def __init__(self, fetcher: DayFetcher, tries: int) -> None:
        self.fetcher = fetcher
        self.tries = tries
        self.last: FetchResult | None = None
        self.failures = 0
        self.progress = 0  # good workload answers; the readiness probe does not use this observer
        self.streak = 0  # fetches in a row that were not a complete, connected answer or unknown_contract

    def reset(self) -> None:
        self.last = None
        self.failures = 0

    def take_failures(self) -> int:
        failures, self.failures = self.failures, 0
        return failures

    @property
    def bridge_unreachable(self) -> bool:
        if self.last is None:
            return False
        outcome = self.last.outcome
        return outcome.tries >= self.tries and (not outcome.complete or not outcome.connected)

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self._record(await self.fetcher.fetch(symbol, expiry, start, end))

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self._record(await self.fetcher.fetch_range(symbol, expiry, start, end))

    async def _record(self, result: FetchResult) -> FetchResult:
        self.last = result
        if self.bridge_unreachable:
            self.failures += 1
        if _is_good_answer(result.outcome):
            self.progress += 1
        self.streak = 0 if _is_good_answer(result.outcome) else self.streak + 1
        return result
