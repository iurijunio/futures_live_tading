import asyncio

import pytest
from bridge_client import (
    BarEvent,
    BridgeClient,
    BridgeErrorEvent,
    FakeBridge,
    FakeConfig,
    FeedStatusEvent,
    GapEvent,
    LateTickEvent,
)
from contracts.bridge import BridgeErrorCode
from sample_data import (
    EXPIRY,
    MINUTE_NS,
    START_NS,
    SYMBOL,
    client_config,
    events_until,
    make_bar,
    make_late_tick,
    make_live_bar,
    make_status,
    next_events,
    wait_until,
)

DELAY_MS = 12


def test_close_delay_late_tick_and_feed_status_reach_the_caller() -> None:
    async def scenario() -> None:
        live_bar = make_live_bar(START_NS, delay=DELAY_MS)
        config = FakeConfig(
            status=make_status(),
            late_tick=make_late_tick(START_NS),
            live_bars=(live_bar,),
        )
        bridge = FakeBridge(config)
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY)
            events = await next_events(client, 3)
            statuses = [event for event in events if isinstance(event, FeedStatusEvent)]
            late = [event for event in events if isinstance(event, LateTickEvent)]
            bars = [event for event in events if isinstance(event, BarEvent)]
            assert statuses[0].status.connection == "CME"
            assert statuses[0].status.delayed is False
            assert late[0].bar_ts == START_NS
            assert bars[0].bar == live_bar.bar
            assert bars[0].close_delay_ms == DELAY_MS
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_live_bar_is_delivered_without_waiting() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig())
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY)
            await asyncio.wait_for(bridge.subscribe_requests.get(), 0.5)
            await bridge.connections[-1].send(make_live_bar(START_NS))
            event = await asyncio.wait_for(client.events.get(), 0.05)
            assert isinstance(event, BarEvent)
            assert event.bar.ts == START_NS
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_no_duplicates_and_time_order_across_history_and_live() -> None:
    async def scenario() -> None:
        first = make_bar(START_NS)
        second = make_bar(START_NS + MINUTE_NS)
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): (second, first)}))
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
            await asyncio.wait_for(bridge.history_requests.get(), 0.5)
            await bridge.connections[-1].send(make_live_bar(second.ts))
            await bridge.connections[-1].send(make_live_bar(second.ts + MINUTE_NS))
            events = await next_events(client, 3)
            timestamps = [event.bar.ts for event in events if isinstance(event, BarEvent)]
            assert timestamps == [START_NS, second.ts, second.ts + MINUTE_NS]
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "code",
    [
        BridgeErrorCode.UNKNOWN_CONTRACT,
        BridgeErrorCode.EXPIRED_CONTRACT,
        BridgeErrorCode.SIMULATED_FEED,
    ],
)
def test_subscription_errors_reach_the_caller(code: BridgeErrorCode) -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(subscription_error=code))
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY)
            event = await asyncio.wait_for(client.events.get(), 0.5)
            assert isinstance(event, BridgeErrorEvent)
            assert event.code is code
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_out_of_order_live_bar_reports_a_gap() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig())
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY)
            await wait_until(lambda: bridge.subscribe_requests.qsize() >= 1)
            await bridge.connections[-1].send(make_live_bar(START_NS + 2 * MINUTE_NS))
            await bridge.connections[-1].send(make_live_bar(START_NS + MINUTE_NS))

            events = await events_until(
                client, lambda items: any(isinstance(item, GapEvent) for item in items)
            )
            gap = next(item for item in events if isinstance(item, GapEvent))
            assert (gap.start, gap.end) == (START_NS + MINUTE_NS, START_NS + 2 * MINUTE_NS)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())
