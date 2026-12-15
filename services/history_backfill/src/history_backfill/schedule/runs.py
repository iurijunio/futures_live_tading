from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from bridge_client import BridgeClientError
from contracts.alerts import AlertKind
from contracts.bar_store import ContractKey
from domain.expiry import Contract

from history_backfill.day import DayBackfill, DayResult
from history_backfill.dependencies import log_unexpected_error
from history_backfill.fetch import DayFetcher, FetchOutcome, FetchResult
from history_backfill.holes.retry import ask_hole
from history_backfill.schedule.planner import RunDue
from history_backfill.store import AlertPublisher, StoreReplyError, StoreUnreachableError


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


class DailyRuns:
    """Executes one due run, keeping the day pending when a dependency is down."""

    def __init__(self, backfill: DayBackfill, reporter: AlertReporter, observer: FetchObserver) -> None:
        self.backfill = backfill
        self.reporter = reporter
        self.observer = observer
        self.outage: str | None = None  # why the run stopped: "bridge", "store", or "unexpected"
        self.stall: tuple[str, str] | None = None  # contract and day where the outage stopped it
        self.done: set[ContractKey] = set()  # contracts settled in this due, skipped on resume
        self.holes_asked: set[tuple[str, date]] = set()
        self.current_due: tuple[date, str] | None = None
        self.reported: set[tuple[str | None, str | None, str | None]] = set()
        self._keep_state = False

    def resume(self) -> None:
        """Keep the settled work of this due when it runs again after an outage wait."""
        self._keep_state = True

    async def execute(self, due: RunDue) -> bool:
        self.outage = None
        identity = (due.trade_date, due.group)
        if identity != self.current_due or not self._keep_state:
            self.current_due = identity
            self.done.clear()
            self.holes_asked.clear()
            self.reported.clear()
        self._keep_state = False
        results: list[tuple[Contract, DayResult]] = []
        for contract in due.contracts:
            key = ContractKey(contract.symbol, contract.expiry)
            if key in self.done:
                self.observer.reset()
                if not await self._refetch_pending(contract, due):
                    return False
                continue
            result = await self._run_contract(contract, due)
            if result is None:
                return False
            self.done.add(key)
            results.append((contract, result))
        await self._check_final(due, results)
        return await self._finish_holes(due)

    async def _run_contract(self, contract: Contract, due: RunDue) -> DayResult | None:
        self.observer.reset()
        key = ContractKey(contract.symbol, contract.expiry)
        day = due.trade_date.isoformat()
        try:
            result = await self.backfill.run(contract, due.trade_date)
            if not await self.check_bridge(key, day):
                self._stall(key, day)
                return None
            self.done.add(key)  # the due day is settled, even if an older day still fails
            if not await self._refetch_pending(contract, due):
                return None
            return result
        except StoreUnreachableError as exc:
            self._stall(key, day, "store")
            await self.report_store(str(exc))
        except StoreReplyError as exc:
            await self.report_store_error(str(exc))
        except (BridgeClientError, OSError) as exc:
            self._stall(key, day)
            await self.reporter.send(AlertKind.BRIDGE_UNREACHABLE, key, day, str(exc))
        except Exception as exc:  # noqa: BLE001 - logged with traceback; the next run still happens
            self.outage = "unexpected"
            log_unexpected_error("daily_run", exc)
        return None

    def _stall(self, key: ContractKey, day: str, outage: str = "bridge") -> None:
        self.outage = outage
        self.stall = (f"{key.symbol} {key.expiry}", day)

    async def _finish_holes(self, due: RunDue) -> bool:
        try:
            if await self._retry_holes(due):
                return True
            self.outage = "bridge"
        except StoreUnreachableError as exc:
            self.outage = "store"
            await self.report_store(str(exc))
        except StoreReplyError as exc:
            await self.report_store_error(str(exc))
        except (BridgeClientError, OSError) as exc:
            self.outage = "bridge"
            await self.reporter.send(AlertKind.BRIDGE_UNREACHABLE, None, None, str(exc))
        except Exception as exc:  # noqa: BLE001 - logged with traceback; the next run still happens
            self.outage = "unexpected"
            log_unexpected_error("daily_run", exc)
        return False

    async def _retry_holes(self, due: RunDue) -> bool:
        reference = self.backfill.windows.reference
        for hole in self.backfill.holes.active():
            group = reference.registry.get(hole.symbol).calendar_group
            if group != due.group:
                continue
            asked = (hole.symbol, hole.trade_date)
            if asked in self.holes_asked:
                continue
            self.holes_asked.add(asked)
            self.observer.reset()
            await ask_hole(hole, self.backfill)
            key = ContractKey(hole.symbol, hole.contracts[0].expiry) if hole.contracts else None
            if not await self.check_bridge(key, hole.trade_date.isoformat()):
                return False
        return True

    async def _refetch_pending(self, contract: Contract, due: RunDue) -> bool:
        """Fetches again every closed day before the run's day that the store does not hold as final.

        Stops at the first day the bridge does not answer and reports it with that day's date, so a
        bridge that is down costs one failed day, not the whole history. True when all of them ran.
        """
        key = ContractKey(contract.symbol, contract.expiry)
        for day in await self.backfill.pending_before(contract, due.trade_date):
            self.observer.reset()
            await self.backfill.run(contract, day)
            if not await self.check_bridge(key, day.isoformat()):
                self._stall(key, day.isoformat())
                return False
        return True

    async def report_store(self, detail: str) -> None:
        await self.reporter.send(AlertKind.STORE_UNREACHABLE, None, None, detail)

    async def report_store_error(self, detail: str) -> None:
        await self.reporter.send(AlertKind.STORE_ERROR, None, None, detail)

    async def check_bridge(self, key: ContractKey | None = None, day: str | None = None) -> bool:
        if self.observer.take_failures() == 0:
            return True
        signal = (key.symbol, key.expiry, day) if key is not None else (None, None, day)
        if signal in self.reported:
            return False
        self.reported.add(signal)
        detail = "bridge did not answer after the configured tries"
        await self.reporter.send(AlertKind.BRIDGE_UNREACHABLE, key, day, detail)
        return False

    async def _check_final(self, due: RunDue, results: Sequence[tuple[Contract, DayResult]]) -> None:
        for contract, result in results:
            if result.status is not None or result.reported:
                continue
            key = ContractKey(contract.symbol, contract.expiry)
            detail = "day is not final after the daily run"
            if result.error is not None:
                detail = f"{detail}: {result.error.value}"
            day = due.trade_date.isoformat()
            await self.reporter.send(AlertKind.DAY_NOT_FINAL, key, day, detail)
