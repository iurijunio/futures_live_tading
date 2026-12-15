from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from bridge_client import BridgeClientError, ClientConfig
from contracts.reference import ReferenceData, load_reference
from service_kit.logging import log_event

from history_backfill.config import DEFAULT_CONFIG_FILE, BackfillConfig, load_config
from history_backfill.day import DayBackfill
from history_backfill.dependencies import log_unexpected_error
from history_backfill.dependency_gate import BridgeLike, BusLike, Dependencies, DependencyGate
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import DailyPlanner, DailyRuns, FetchObserver, RunDue
from history_backfill.store import (
    STORE_TRANSPORT_ERRORS,
    StoreClient,
    StoreReplyError,
    StoreUnreachableError,
)
from history_backfill.windows import ContractWindow

MARKET_DIR = Path(__file__).resolve().parents[4] / "config" / "market"
NS_PER_SECOND = 1_000_000_000
STARTUP_ERRORS = (OSError, ValueError, KeyError, TypeError)
DEPENDENCY_OUTAGES = frozenset({"bridge", "store"})


@dataclass(frozen=True, slots=True)
class Runtime:
    clock: Callable[[], int]
    sleep: Callable[[float], Awaitable[None]]
    prepare: Callable[[], Awaitable[bool]]
    reset: Callable[[], None]
    recover: Callable[[str], Awaitable[bool]]
    stop: Callable[[], bool] | None = None


@dataclass(slots=True)
class ResumeState:
    """Remembers one stalled position, so a resume without progress stops the operation."""

    seen: bool = False
    position: tuple[str, str] | None = None
    progress: int = 0

    def repeated(self, position: tuple[str, str] | None, progress: int) -> bool:
        """True when the same place failed again and nothing new was stored in between."""
        repeated = self.seen and position == self.position and progress == self.progress
        self.seen, self.position, self.progress = True, position, progress
        return repeated


def run(
    config_path: Path = DEFAULT_CONFIG_FILE,
    market_dir: Path = MARKET_DIR,
    deps: Dependencies | None = None,
) -> int:
    """A bad config or registry stops startup; a dependency outage never does."""
    try:
        config = load_config(config_path)
        reference = load_reference(market_dir)
    except STARTUP_ERRORS as exc:
        log_event("startup_failed", error=str(exc))
        return 1
    asyncio.run(_serve(config, reference, market_dir, deps or Dependencies()))
    return 0


async def _serve(
    config: BackfillConfig, reference: ReferenceData, market_dir: Path, deps: Dependencies
) -> None:
    bus = deps.bus_factory(config.store.nats_url, config.store.request_timeout)
    client = deps.bridge_factory(client_config(config, market_dir, deps.clock))
    gate = DependencyGate(config, reference, deps, bus, client)
    reporter = gate.reporter
    try:
        fetcher = DayFetcher(client, deps.clock, deps.sleep, config.retry)
        observer = FetchObserver(fetcher, config.retry.tries)
        store = StoreClient(bus, reference.registry)
        windows = ContractWindow(reference)
        backfill = DayBackfill(observer, store, reporter.alerts, windows, deps.clock)
        watch = BridgeWatch(observer, reporter, config.load.max_bridge_failures)
        planner = LoadPlanner(store, windows, config.load.earliest, deps.clock, config.load.request_months)
        load = InitialLoad(planner, backfill, observer, watch)
        runs = DailyRuns(backfill, reporter, observer)
        runtime = Runtime(deps.clock, deps.sleep, gate.prepare, gate.reset, gate.recover, deps.stop)
        await Service(load, DailyPlanner(windows, config.schedule), runs, runtime).run()
    finally:
        await close_dependencies(client, bus)


async def close_dependencies(client: BridgeLike, bus: BusLike) -> None:
    for close in (client.close, bus.close):
        try:
            await close()
        except (*STORE_TRANSPORT_ERRORS, StoreUnreachableError, BridgeClientError) as exc:
            # swallow: shutdown cannot revive a dead dependency
            log_event("close_failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - logged with traceback; shutdown keeps going
            log_unexpected_error("close_dependencies", exc)


def client_config(config: BackfillConfig, market_dir: Path, clock: Callable[[], int]) -> ClientConfig:
    return ClientConfig(
        token=config.token,
        host=config.bridge.host,
        port=config.bridge.port,
        history_timeout=config.bridge.history_timeout,
        market_dir=market_dir,
        clock=clock,
    )


class Service:
    """Runs the initial load, then sleeps to each group's daily run."""

    def __init__(
        self,
        load: InitialLoad,
        planner: DailyPlanner,
        runs: DailyRuns,
        runtime: Runtime,
    ) -> None:
        self.load = load
        self.planner = planner
        self.runs = runs
        self.runtime = runtime

    async def run(self) -> None:
        await self._initial()
        done_at = self.runtime.clock() - 1
        while self.runtime.stop is None or not self.runtime.stop():
            dues = self.planner.next_due(done_at)
            if not dues:
                log_event("no_due_run")
                return
            await self._wait(dues[0].at)
            done_at = dues[0].at
            await self._run_due_group(dues)

    async def _initial(self) -> None:
        try:
            await self._initial_until_done()
        except StoreUnreachableError as exc:
            await self.runs.report_store(str(exc))
        except StoreReplyError as exc:
            await self.runs.report_store_error(str(exc))
        except Exception as exc:  # noqa: BLE001 - logged with traceback; daily updates still go on
            log_unexpected_error("initial_load", exc)

    async def _initial_until_done(self) -> None:
        resume = ResumeState()
        while True:
            if not await self.runtime.prepare():
                return  # a setup fault stops this work, not the service
            if await self.load.run():
                return
            if self.load.outage not in DEPENDENCY_OUTAGES:
                return  # a typed store error or a bug is not an outage to wait for
            progress = self.load.observer.progress
            if resume.repeated(self.load.stall, progress):
                return  # the same place failed again: the next daily run retries that day
            if not await self.runtime.recover(self.load.outage):
                return  # a setup fault found while recovering keeps the service alive

    async def _run_due_group(self, dues: Sequence[RunDue]) -> None:
        for due in dues:
            if not await self._run_due(due):
                return

    async def _run_due(self, due: RunDue) -> bool:
        resume = ResumeState()
        while True:
            try:
                if not await self.runtime.prepare():
                    self.runtime.reset()
                    return False
                completed = await self.runs.execute(due)
            except Exception as exc:  # noqa: BLE001 - logged with traceback; the next due still runs
                log_unexpected_error("daily_run", exc)
                self.runtime.reset()
                return False
            if completed:
                return True
            if self.runs.outage not in DEPENDENCY_OUTAGES:
                self.runtime.reset()
                return False
            progress = self.runs.observer.progress
            if resume.repeated(self.runs.stall, progress):
                return False  # one failed day is enough; the next daily run retries it
            if not await self.runtime.recover(self.runs.outage):
                self.runtime.reset()
                return False
            self.runs.resume()  # the same due, not a new daily run: keep what is already settled

    async def _wait(self, at: int) -> None:
        remaining = (at - self.runtime.clock()) / NS_PER_SECOND
        if remaining > 0:
            await self.runtime.sleep(remaining)


if __name__ == "__main__":
    raise SystemExit(run())
