from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from contracts.alerts import AlertKind
from contracts.bar_store import ContractKey
from domain.expiry import Contract
from nats.errors import Error as NatsError
from service_kit.logging import log_event

from history_backfill.day import DayBackfill, DayResult
from history_backfill.fetch import DayFetcher, FetchResult
from history_backfill.schedule.planner import RunDue, RunKind
from history_backfill.store import AlertPublisher

DEPENDENCY_ERRORS = (NatsError, OSError, RuntimeError, ValueError)


@dataclass(frozen=True, slots=True)
class AlertReporter:
    """One alert is one JSON log line and one versioned NATS message."""

    alerts: AlertPublisher
    clock: Callable[[], int]

    async def send(self, kind: AlertKind, key: ContractKey | None, day: str | None, detail: str) -> None:
        log_event(kind.value, contract=_fields(key), trade_date=day, detail=detail)
        try:
            # Best effort: an alert outage must not replace the failure that caused it.
            await self.alerts.send(kind, key, day, detail, self.clock())
        except DEPENDENCY_ERRORS as exc:  # swallow: the loop retries the day on the next run
            log_event("alert_publish_failed", kind=kind.value, detail=str(exc))


class FetchObserver:
    """Reads the fetch outcome that `DayFetcher` hides behind its retries."""

    def __init__(self, fetcher: DayFetcher, tries: int) -> None:
        self.fetcher = fetcher
        self.tries = tries
        self.last: FetchResult | None = None
        self.failures = 0

    def reset(self) -> None:
        self.last = None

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
        self.last = await self.fetcher.fetch(symbol, expiry, start, end)
        if self.bridge_unreachable:
            self.failures += 1
        return self.last


class DailyRuns:
    """Executes one due run, keeping the day pending when a dependency is down."""

    def __init__(self, backfill: DayBackfill, reporter: AlertReporter, observer: FetchObserver) -> None:
        self.backfill = backfill
        self.reporter = reporter
        self.observer = observer

    async def execute(self, due: RunDue) -> bool:
        results: list[tuple[Contract, DayResult]] = []
        for contract in due.contracts:
            self.observer.reset()
            key = ContractKey(contract.symbol, contract.expiry)
            day = due.trade_date.isoformat()
            try:
                result = await self.backfill.run(contract, due.trade_date)
            except DEPENDENCY_ERRORS as exc:
                await self.report_store(str(exc))
                return False
            if not await self.check_bridge(key, day):
                return False
            results.append((contract, result))
        if due.kind is RunKind.SECOND:
            await self._check_final(due, results)
        return True

    async def report_store(self, detail: str) -> None:
        await self.reporter.send(AlertKind.STORE_UNREACHABLE, None, None, detail)

    async def check_bridge(self, key: ContractKey | None = None, day: str | None = None) -> bool:
        if self.observer.take_failures() == 0:
            return True
        detail = "bridge did not answer after the configured tries"
        await self.reporter.send(AlertKind.BRIDGE_UNREACHABLE, key, day, detail)
        return False

    async def _check_final(self, due: RunDue, results: Sequence[tuple[Contract, DayResult]]) -> None:
        for contract, result in results:
            if result.status is not None:
                continue
            key = ContractKey(contract.symbol, contract.expiry)
            detail = "day is not final after the second run"
            if result.error is not None:
                detail = f"{detail}: {result.error.value}"
            day = due.trade_date.isoformat()
            await self.reporter.send(AlertKind.DAY_NOT_FINAL, key, day, detail)


def _fields(key: ContractKey | None) -> dict[str, str] | None:
    return None if key is None else {"symbol": key.symbol, "expiry": key.expiry}
