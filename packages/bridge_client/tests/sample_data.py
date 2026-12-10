import asyncio
from collections.abc import Callable
from dataclasses import replace

from bridge_client import BridgeClient, ClientConfig
from bridge_client.events import BridgeEvent
from contracts.bars import BAR_HISTORY, SCHEMA_VERSION, BarMessage
from contracts.bridge import PROTOCOL_VERSION, Bar, FeedStatus, LateTick

MINUTE_NS = 60 * 1_000_000_000
START_NS = 1_735_689_600_000_000_000
SYMBOL = "MNQ"
EXPIRY = "2027-03"


def client_config(port: int, **overrides: object) -> ClientConfig:
    return replace(
        ClientConfig(token="test-token", port=port, connect_timeout=0.5, history_timeout=0.2),
        **overrides,
    )


def make_bar(ts: int, *, source: str = BAR_HISTORY, price: int = 2_050_025) -> BarMessage:
    return BarMessage(
        schema_version=SCHEMA_VERSION,
        symbol=SYMBOL,
        expiry=EXPIRY,
        ts=ts,
        open=price,
        high=price + 25,
        low=price - 25,
        close=price,
        volume=10,
        source=source,
    )


def make_live_bar(ts: int, delay: int = 3) -> Bar:
    return Bar(PROTOCOL_VERSION, make_bar(ts, source="live"), delay)


def make_status() -> FeedStatus:
    return FeedStatus(PROTOCOL_VERSION, "CME", True, False, START_NS)


def make_late_tick(ts: int) -> LateTick:
    return LateTick(PROTOCOL_VERSION, SYMBOL, EXPIRY, ts)


async def next_events(client: BridgeClient, count: int, timeout: float = 0.5) -> list[BridgeEvent]:
    events: list[BridgeEvent] = []
    for _ in range(count):
        events.append(await asyncio.wait_for(client.events.get(), timeout))
    return events


async def events_until(
    client: BridgeClient,
    predicate: Callable[[list[BridgeEvent]], bool],
    timeout: float = 0.5,
) -> list[BridgeEvent]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    events: list[BridgeEvent] = []
    while not predicate(events):
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError("expected event was not delivered before the timeout")
        events.append(await asyncio.wait_for(client.events.get(), remaining))
    return events


async def wait_until(predicate: Callable[[], bool], timeout: float = 0.5) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition was not met before the timeout")
        await asyncio.sleep(0.005)
