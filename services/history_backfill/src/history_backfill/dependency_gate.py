from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import time_ns
from typing import Protocol

from bridge_client import (
    BridgeClient,
    BridgeClientError,
    BridgeResponseError,
    ClientConfig,
    ConnectionRejectedError,
)
from bridge_client.events import BridgeEvent
from contracts.alerts import AlertKind
from contracts.bar_store import SCHEMA_VERSION, ContractKey, StatusReport
from contracts.bars import BarMessage
from contracts.bridge import BridgeErrorCode
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bars import NS_PER_MINUTE
from domain.expiry import Contract, generate_contracts

from history_backfill.config import BackfillConfig, RetryConfig
from history_backfill.schedule import AlertReporter
from history_backfill.store import (
    STORE_TRANSPORT_ERRORS,
    AlertPublisher,
    NatsBus,
    StoreClient,
    StoreReplyError,
    StoreUnreachableError,
)
from history_backfill.store.readiness import WaitContext, WaitResult, wait_for_dependency
from history_backfill.windows import ContractWindow

SETUP_REJECTIONS = frozenset({BridgeErrorCode.BAD_TOKEN, BridgeErrorCode.BAD_VERSION})


@dataclass(frozen=True, slots=True)
class GateAlerts:
    """Outage and setup-fault alerts for one wait; recovery stays quiet about known outages."""

    reporter: AlertReporter
    kind: AlertKind = AlertKind.BRIDGE_UNREACHABLE
    announce_outage: bool = True

    async def outage(self, detail: str) -> None:
        if self.announce_outage:
            await self.reporter.send(self.kind, None, None, detail)

    async def fatal(self, detail: str) -> None:
        await self.reporter.send(self.kind, None, None, detail)


class BridgeNotAnsweringError(RuntimeError):
    """The bridge is not ready to serve history yet; the wait loop retries it."""


class BridgeSetupError(RuntimeError):
    """A definitive bridge rejection that must not be retried."""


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
    alerts: GateAlerts,
) -> WaitResult:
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

    stop = deps.stop if deps.stop is not None else (lambda: False)
    context = WaitContext(retry, deps.sleep, stop, alerts.outage, dependency="store")
    return await wait_for_dependency(probe, context)


async def wait_for_bridge(
    client: BridgeLike,
    reference: ReferenceData,
    retry: RetryConfig,
    deps: Dependencies,
    alerts: GateAlerts,
) -> WaitResult:
    """Waits until the bridge connects and answers a history request, logging each try."""

    async def probe() -> None:
        await _connect_and_probe(client, reference, deps.clock)

    async def fatal(exc: Exception) -> bool:
        if not isinstance(exc, BridgeSetupError):
            return False
        await alerts.fatal(str(exc))
        return True

    stop = deps.stop if deps.stop is not None else (lambda: False)
    context = WaitContext(
        retry,
        deps.sleep,
        stop,
        alerts.outage,
        dependency="bridge",
        retryable=BridgeNotAnsweringError,
        on_fatal=fatal,
    )
    return await wait_for_dependency(probe, context)


async def _connect_and_probe(client: BridgeLike, reference: ReferenceData, clock: Callable[[], int]) -> None:
    try:
        await client.close()
        _drain_events(client.events)
        await client.connect()
        _drain_events(client.events)
    except ConnectionRejectedError as exc:
        if exc.code in SETUP_REJECTIONS:
            raise BridgeSetupError(str(exc)) from exc
        raise BridgeNotAnsweringError(str(exc)) from exc
    except (BridgeClientError, OSError) as exc:
        raise BridgeNotAnsweringError(str(exc)) from exc
    try:
        symbol = reference.registry.symbols()[0]
        now = clock()
        expiry = probe_contracts(reference, symbol, now)[0].expiry
        await client.history(symbol, expiry, now - NS_PER_MINUTE, now)
    except BridgeResponseError as exc:
        if exc.code is BridgeErrorCode.UNKNOWN_CONTRACT:
            return
        if exc.code is BridgeErrorCode.SIMULATED_FEED:
            raise BridgeSetupError(str(exc)) from exc
        raise BridgeNotAnsweringError(str(exc)) from exc
    except (BridgeClientError, OSError) as exc:
        raise BridgeNotAnsweringError(str(exc)) from exc


def _drain_events(events: asyncio.Queue[BridgeEvent]) -> None:
    while True:
        try:
            events.get_nowait()
        except asyncio.QueueEmpty:
            return


class DependencyGate:
    """Waits for the store and the history-capable bridge, and recovers them after an outage."""

    def __init__(
        self,
        config: BackfillConfig,
        reference: ReferenceData,
        deps: Dependencies,
        bus: BusLike,
        client: BridgeLike,
    ) -> None:
        self.config = config
        self.reference = reference
        self.deps = deps
        self.bus = bus
        self.client = client
        self.reporter = AlertReporter(AlertPublisher(bus), deps.clock)
        self.store_alerts = GateAlerts(self.reporter, AlertKind.STORE_UNREACHABLE)
        self.bridge_alerts = GateAlerts(self.reporter)
        self.quiet_store = GateAlerts(self.reporter, AlertKind.STORE_UNREACHABLE, False)
        self.quiet_bridge = GateAlerts(self.reporter, announce_outage=False)
        self.bus_ready = False
        self.bridge_ready = False

    async def prepare(self) -> bool:
        if not self.bus_ready:
            result = await wait_for_store(
                self.bus, self.reference, self.config.retry, self.deps, self.store_alerts
            )
            self.bus_ready = result is WaitResult.ANSWERED
        if not self.bus_ready:
            return False
        if not self.bridge_ready:
            result = await wait_for_bridge(
                self.client, self.reference, self.config.retry, self.deps, self.bridge_alerts
            )
            self.bridge_ready = result is WaitResult.ANSWERED
        return self.bridge_ready

    def reset(self) -> None:
        self.bus_ready = False
        self.bridge_ready = False

    async def recover(self, dependency: str) -> bool:
        if dependency == "store":
            result = await wait_for_store(
                self.bus, self.reference, self.config.retry, self.deps, self.quiet_store
            )
            self.bus_ready = result is WaitResult.ANSWERED
            return self.bus_ready
        if dependency == "bridge":
            result = await wait_for_bridge(
                self.client, self.reference, self.config.retry, self.deps, self.quiet_bridge
            )
            self.bridge_ready = result is WaitResult.ANSWERED
            return self.bridge_ready
        return False
