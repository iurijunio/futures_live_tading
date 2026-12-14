from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from time import time_ns
from typing import Protocol

from bridge_client import BridgeClient, BridgeClientError, ClientConfig
from bridge_client.events import BridgeEvent
from contracts.alerts import AlertKind
from contracts.bars import BarMessage
from contracts.reference import ReferenceData, load_reference
from nats.errors import Error as NatsError
from service_kit.logging import log_event

from history_backfill.config import DEFAULT_CONFIG_FILE, BackfillConfig, RetryConfig, load_config
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.load import InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, DailyPlanner, DailyRuns, FetchObserver
from history_backfill.store import AlertPublisher, NatsBus, StoreClient

MARKET_DIR = Path(__file__).resolve().parents[4] / "config" / "market"
NS_PER_SECOND = 1_000_000_000
MAX_RETRY_WAIT = 60.0
STARTUP_ERRORS = (OSError, ValueError, KeyError, TypeError)
DEPENDENCY_ERRORS = (NatsError, OSError, RuntimeError, ValueError)


class BridgeLike(Protocol):
    events: asyncio.Queue[BridgeEvent]

    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[BarMessage, ...]: ...


class BusLike(Protocol):
    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def request(self, subject: str, payload: bytes) -> bytes: ...

    async def publish(self, subject: str, payload: bytes) -> None: ...


@dataclass(frozen=True, slots=True)
class Dependencies:
    """Injection points; tests replace the network, clock and sleep."""

    bridge_factory: Callable[[ClientConfig], BridgeLike] = BridgeClient
    bus_factory: Callable[[str, float], BusLike] = NatsBus
    clock: Callable[[], int] = time_ns
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    stop: Callable[[], bool] | None = None


@dataclass(slots=True)
class Connection:
    ready: bool = False


@dataclass(frozen=True, slots=True)
class Runtime:
    clock: Callable[[], int]
    sleep: Callable[[float], Awaitable[None]]
    reporter: AlertReporter
    retry: RetryConfig
    prepare: Callable[[], Awaitable[bool]]
    reset: Callable[[], None]
    stop: Callable[[], bool] | None = None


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
    reporter = AlertReporter(AlertPublisher(bus), deps.clock)
    client = deps.bridge_factory(_client_config(config, market_dir, deps.clock))
    bus_state = Connection()
    bridge_state = Connection()

    async def prepare() -> bool:
        store_ready = await _connect_bus(bus, reporter, bus_state)
        bridge_ready = await _connect_bridge(client, reporter, bridge_state)
        return store_ready and bridge_ready

    def reset() -> None:
        bus_state.ready = False
        bridge_state.ready = False

    try:
        fetcher = DayFetcher(client, deps.clock, deps.sleep, config.retry)
        observer = FetchObserver(fetcher, config.retry.tries)
        store = StoreClient(bus, reference.registry)
        backfill = DayBackfill(observer, store, reporter.alerts, reference, deps.clock)
        load = InitialLoad(LoadPlanner(store, reference, config.load.earliest, deps.clock), backfill)
        runs = DailyRuns(backfill, reporter, observer)
        runtime = Runtime(deps.clock, deps.sleep, reporter, config.retry, prepare, reset, deps.stop)
        await Service(load, DailyPlanner(reference, config.schedule), runs, runtime).run()
    finally:
        await _close(client, bus)


async def _close(client: BridgeLike, bus: BusLike) -> None:
    for close in (client.close, bus.close):
        try:
            await close()
        except DEPENDENCY_ERRORS as exc:  # swallow: shutdown cannot revive a dead dependency
            log_event("close_failed", error=str(exc))


async def _connect_bus(bus: BusLike, reporter: AlertReporter, state: Connection) -> bool:
    if state.ready:
        return True
    try:
        await bus.connect()
        state.ready = True
        return True
    except DEPENDENCY_ERRORS as exc:
        await reporter.send(AlertKind.STORE_UNREACHABLE, None, None, str(exc))
        return False


async def _connect_bridge(client: BridgeLike, reporter: AlertReporter, state: Connection) -> bool:
    if state.ready:
        return True
    try:
        await client.connect()
        state.ready = True
        return True
    except (BridgeClientError, OSError) as exc:
        await reporter.send(AlertKind.BRIDGE_UNREACHABLE, None, None, str(exc))
        return False


def _client_config(config: BackfillConfig, market_dir: Path, clock: Callable[[], int]) -> ClientConfig:
    return ClientConfig(
        token=config.token,
        host=config.bridge.host,
        port=config.bridge.port,
        history_timeout=config.bridge.history_timeout,
        market_dir=market_dir,
        clock=clock,
    )


class Service:
    """Runs the initial load, then sleeps to each after-close and second run."""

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
        self.wait = runtime.retry.first_wait

    async def run(self) -> None:
        await self._initial()
        done_at = self.runtime.clock() - 1
        while self.runtime.stop is None or not self.runtime.stop():
            dues = self.planner.next_due(done_at)
            if not dues:
                log_event("no_due_run")
                return
            await self._wait(dues[0].at)
            if not await self.runtime.prepare():
                await self._backoff()
                continue
            success = True
            for due in dues:
                if not await self.runs.execute(due):
                    success = False
            if success:
                done_at = dues[0].at
                self.wait = self.runtime.retry.first_wait
            else:
                self.runtime.reset()
                await self._backoff()

    async def _initial(self) -> None:
        if not await self.runtime.prepare():
            return
        try:
            await self.load.run()
        except DEPENDENCY_ERRORS as exc:
            await self.runs.report_store(str(exc))
        await self.runs.check_bridge()

    async def _backoff(self) -> None:
        await self.runtime.sleep(self.wait)
        self.wait = min(self.wait * self.runtime.retry.factor, MAX_RETRY_WAIT)

    async def _wait(self, at: int) -> None:
        remaining = (at - self.runtime.clock()) / NS_PER_SECOND
        if remaining > 0:
            await self.runtime.sleep(remaining)


if __name__ == "__main__":
    raise SystemExit(run())
