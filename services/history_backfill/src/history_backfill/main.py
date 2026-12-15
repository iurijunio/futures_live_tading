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
from contracts.bar_store import SCHEMA_VERSION, ContractKey, StatusReport
from contracts.bars import BarMessage
from contracts.reference import ReferenceData, load_reference
from domain.bar_quality import bar_datetime
from domain.expiry import Contract, generate_contracts
from service_kit.logging import log_event

from history_backfill.config import DEFAULT_CONFIG_FILE, BackfillConfig, RetryConfig, load_config
from history_backfill.day import DayBackfill
from history_backfill.dependencies import log_unexpected_error
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, DailyPlanner, DailyRuns, FetchObserver
from history_backfill.store import (
    STORE_TRANSPORT_ERRORS,
    AlertPublisher,
    NatsBus,
    StoreClient,
    StoreReplyError,
    StoreUnreachableError,
)
from history_backfill.store.readiness import wait_until_answering
from history_backfill.windows import ContractWindow

MARKET_DIR = Path(__file__).resolve().parents[4] / "config" / "market"
NS_PER_SECOND = 1_000_000_000
STARTUP_ERRORS = (OSError, ValueError, KeyError, TypeError)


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
    client = deps.bridge_factory(client_config(config, market_dir, deps.clock))
    bus_state = Connection()
    bridge_state = Connection()

    async def prepare() -> bool:
        if not bus_state.ready:
            bus_state.ready = await wait_for_store(bus, reference, config.retry, deps, reporter)
        bridge_ready = await connect_bridge(client, reporter, bridge_state)
        return bus_state.ready and bridge_ready

    def reset() -> None:
        bus_state.ready = False
        bridge_state.ready = False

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
        runtime = Runtime(deps.clock, deps.sleep, prepare, reset, deps.stop)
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


def probe_contracts(reference: ReferenceData, symbol: str, now: int) -> list[Contract]:
    """Contracts of the symbol for the year of `now`: real expiries for the readiness probe."""
    instrument = reference.registry.get(symbol)
    calendar = ContractWindow(reference).calendar(symbol)
    year = bar_datetime(now).date().year
    return list(generate_contracts(instrument, calendar, year, year))


async def wait_for_store(
    bus: BusLike,
    reference: ReferenceData,
    retry: RetryConfig,
    deps: Dependencies,
    reporter: AlertReporter,
) -> bool:
    """Waits until the NATS bus connects and `bar_store` answers a status request.

    Retries on the configured schedule until `stop`; the probe asks one day of the first registry
    contract, so any typed store reply proves the store is answering.
    """
    symbol = reference.registry.symbols()[0]
    expiry = probe_contracts(reference, symbol, deps.clock())[0].expiry
    day = bar_datetime(deps.clock()).date().isoformat()
    report = StatusReport(SCHEMA_VERSION, ContractKey(symbol, expiry), day, day, deps.clock())

    async def probe() -> None:
        try:
            await bus.connect()
        except STORE_TRANSPORT_ERRORS as exc:
            raise StoreUnreachableError(str(exc)) from exc
        try:
            await StoreClient(bus, reference.registry).status(report)
        except StoreReplyError:
            return  # any typed reply proves the store is answering, even an error

    async def alert_once(detail: str) -> None:
        await reporter.send(AlertKind.STORE_UNREACHABLE, None, None, detail)

    stop = deps.stop if deps.stop is not None else (lambda: False)
    return await wait_until_answering(probe, retry, deps.sleep, stop, alert_once)


async def connect_bridge(client: BridgeLike, reporter: AlertReporter, state: Connection) -> bool:
    if state.ready:
        return True
    try:
        await client.connect()
        state.ready = True
        return True
    except (BridgeClientError, OSError) as exc:
        await reporter.send(AlertKind.BRIDGE_UNREACHABLE, None, None, str(exc))
        return False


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
            try:
                if not await self.runtime.prepare():
                    continue
                for due in dues:
                    if not await self.runs.execute(due):
                        self.runtime.reset()
                        break
            except Exception as exc:  # noqa: BLE001 - logged with traceback; the next due still runs
                log_unexpected_error("daily_run", exc)
                self.runtime.reset()
                continue

    async def _initial(self) -> None:
        try:
            if not await self.runtime.prepare():
                return
            if not await self.load.run():
                return  # the stop is already reported; the next start resumes the load
        except (StoreUnreachableError, StoreReplyError) as exc:
            await self.runs.report_store(str(exc))
        except Exception as exc:  # noqa: BLE001 - logged with traceback; daily updates still go on
            log_unexpected_error("initial_load", exc)
        await self.runs.check_bridge()

    async def _wait(self, at: int) -> None:
        remaining = (at - self.runtime.clock()) / NS_PER_SECOND
        if remaining > 0:
            await self.runtime.sleep(remaining)


if __name__ == "__main__":
    raise SystemExit(run())
