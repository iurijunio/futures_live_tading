import asyncio

import pytest
from bridge_client import (
    BarEvent,
    BridgeClient,
    BridgeErrorEvent,
    BridgeResponseError,
    BridgeTimeoutError,
    FakeBridge,
    FakeConfig,
    HistoryBehavior,
    HistoryIncompleteError,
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
    make_live_bar,
    wait_until,
)


async def connected_client(config: FakeConfig, **overrides: object) -> tuple[BridgeClient, FakeBridge]:
    bridge = FakeBridge(config)
    port = await bridge.start()
    client = BridgeClient(client_config(port, **overrides))
    await client.connect()
    return client, bridge


def test_history_is_sorted_and_deduplicates_request_ids() -> None:
    async def scenario() -> None:
        first = make_bar(START_NS + MINUTE_NS)
        second = make_bar(START_NS)
        config = FakeConfig(history={(SYMBOL, EXPIRY): (first, second)})
        client, bridge = await connected_client(config)
        try:
            result = await client.history(SYMBOL, EXPIRY, START_NS, START_NS + 2 * MINUTE_NS)
            assert [bar.ts for bar in result] == [START_NS, START_NS + MINUTE_NS]
            assert [bar.source for bar in result] == ["history", "history"]
            again = await client.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
            assert [bar.ts for bar in again] == [START_NS]
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_missing_end_marker_times_out() -> None:
    async def scenario() -> None:
        config = FakeConfig(
            history={(SYMBOL, EXPIRY): (make_bar(START_NS),)},
            behavior=HistoryBehavior.MISSING_END,
        )
        client, bridge = await connected_client(config, history_timeout=0.05)
        try:
            with pytest.raises(BridgeTimeoutError, match="history"):
                await client.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_wrong_declared_count_is_a_typed_error() -> None:
    async def scenario() -> None:
        config = FakeConfig(
            history={(SYMBOL, EXPIRY): (make_bar(START_NS),)},
            behavior=HistoryBehavior.WRONG_COUNT,
        )
        client, bridge = await connected_client(config)
        try:
            with pytest.raises(HistoryIncompleteError, match="declared 2 bars"):
                await client.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_empty_range_is_success_and_disconnect_is_an_error() -> None:
    async def scenario() -> None:
        empty, bridge = await connected_client(FakeConfig())
        try:
            result = await empty.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
            assert result == ()
        finally:
            await empty.close()
            await bridge.stop()

        failed = FakeConfig(
            behavior=HistoryBehavior.ERROR,
            history_error_code=BridgeErrorCode.DATA_DISCONNECTED,
        )
        broken, broken_bridge = await connected_client(failed)
        try:
            with pytest.raises(BridgeResponseError) as error:
                await broken.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
            assert error.value.code is BridgeErrorCode.DATA_DISCONNECTED
        finally:
            await broken.close()
            await broken_bridge.stop()

    asyncio.run(scenario())


def test_late_reply_after_timeout_does_not_drop_the_connection() -> None:
    async def scenario() -> None:
        config = FakeConfig(
            history={(SYMBOL, EXPIRY): (make_bar(START_NS),)},
            history_delay=0.2,
        )
        bridge = FakeBridge(config)
        port = await bridge.start()
        client = BridgeClient(client_config(port, history_timeout=0.05))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY)
            with pytest.raises(BridgeTimeoutError):
                await client.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
            await wait_until(lambda: bridge.history_requests.qsize() >= 1)

            await events_until(
                client,
                lambda items: any(
                    isinstance(item, BridgeErrorEvent) and item.request_id is not None for item in items
                ),
            )
            assert client.reconnect_delays == []
            assert client._connection is not None

            await bridge.connections[-1].send(make_live_bar(START_NS))
            delivered = await events_until(
                client, lambda items: any(isinstance(item, BarEvent) for item in items)
            )
            bar = next(item for item in delivered if isinstance(item, BarEvent))
            assert bar.bar.ts == START_NS
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())
