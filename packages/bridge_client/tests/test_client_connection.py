import asyncio

import pytest
from bridge_client import (
    BarEvent,
    BridgeClient,
    BridgeClientError,
    ConnectionRejectedError,
    FakeBridge,
    FakeConfig,
)
from contracts.bridge import PROTOCOL_VERSION, BridgeErrorCode, Heartbeat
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

MIN_HEARTBEATS = 2
RESTORED_SUBSCRIPTIONS = 2


def test_bad_token_is_a_typed_error_and_closes() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(token="right-token"))
        port = await bridge.start()
        client = BridgeClient(client_config(port, token="wrong-token"))
        try:
            with pytest.raises(ConnectionRejectedError) as error:
                await client.connect()
            assert error.value.code is BridgeErrorCode.BAD_TOKEN
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_bad_version_is_a_typed_error() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(reject_code=BridgeErrorCode.BAD_VERSION))
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            with pytest.raises(ConnectionRejectedError) as error:
                await client.connect()
            assert error.value.code is BridgeErrorCode.BAD_VERSION
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_silent_bridge_triggers_a_fast_reconnect() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig())
        port = await bridge.start()
        client = BridgeClient(
            client_config(
                port,
                heartbeat_interval=0.01,
                heartbeat_timeout=0.02,
                reconnect_base_delay=0.01,
            )
        )
        try:
            await client.connect()
            await wait_until(lambda: len(client.reconnect_delays) >= 1)
            assert client.reconnect_delays[0] == pytest.approx(0.01)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_echoed_heartbeats_keep_the_connection_open() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(echo_heartbeat=True))
        port = await bridge.start()
        client = BridgeClient(
            client_config(
                port,
                heartbeat_interval=0.01,
                heartbeat_timeout=0.05,
                reconnect_base_delay=0.01,
            )
        )
        try:
            await client.connect()

            def heartbeats_received() -> bool:
                return sum(isinstance(item, Heartbeat) for item in bridge.received) >= MIN_HEARTBEATS

            await wait_until(heartbeats_received, timeout=1)
            client_heartbeats = [item for item in bridge.received if isinstance(item, Heartbeat)]
            assert client.reconnect_delays == []
            assert len(client_heartbeats) >= MIN_HEARTBEATS
            assert all(item.protocol_version == PROTOCOL_VERSION for item in client_heartbeats)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_reconnect_delays_grow_and_subscriptions_are_restored() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(fail_reconnect_attempts=2))
        port = await bridge.start()
        client = BridgeClient(
            client_config(
                port,
                reconnect_base_delay=0.01,
                reconnect_max_delay=0.04,
            )
        )
        try:
            await client.connect()
            await client.subscribe("MNQ", "2027-03")
            await wait_until(lambda: bridge.subscribe_requests.qsize() >= 1)

            await bridge.connections[-1].close()
            await wait_until(lambda: bridge.subscribe_requests.qsize() >= RESTORED_SUBSCRIPTIONS)

            assert client.reconnect_delays == pytest.approx([0.01, 0.02, 0.04])
            await bridge.connections[-1].send(make_live_bar(START_NS))
            delivered = await events_until(
                client, lambda items: any(isinstance(item, BarEvent) for item in items)
            )
            assert next(item for item in delivered if isinstance(item, BarEvent)).bar.ts == START_NS

            restored = []
            while not bridge.subscribe_requests.empty():
                restored.append(bridge.subscribe_requests.get_nowait())
            assert [(item.symbol, item.expiry) for item in restored] == [
                ("MNQ", "2027-03"),
                ("MNQ", "2027-03"),
            ]
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_backoff_resets_after_a_successful_reconnect() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(fail_reconnect_attempts=1))
        port = await bridge.start()
        client = BridgeClient(client_config(port, reconnect_base_delay=0.01, reconnect_max_delay=0.08))
        try:
            await client.connect()
            for expected, connections in (([0.01, 0.02], 3), ([0.01], 4)):
                before = len(client.reconnect_delays)
                count = len(expected)
                await bridge.connections[-1].close()
                await wait_until(
                    lambda before=before, count=count: len(client.reconnect_delays) >= before + count
                )
                await wait_until(lambda connections=connections: len(bridge.connections) >= connections)
            assert client.reconnect_delays == pytest.approx([0.01, 0.02, 0.01])
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_failed_connect_is_typed_and_retryable() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig(reject_code=BridgeErrorCode.BAD_TOKEN))
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            for _ in range(2):
                with pytest.raises(ConnectionRejectedError):
                    await client.connect()
            assert client.reconnect_delays == []
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_refused_port_raises_a_typed_error() -> None:
    async def scenario() -> None:
        bridge = FakeBridge(FakeConfig())
        port = await bridge.start()
        await bridge.stop()
        client = BridgeClient(client_config(port))
        try:
            with pytest.raises(BridgeClientError):
                await client.connect()
        finally:
            await client.close()

    asyncio.run(scenario())


def test_close_leaves_no_client_tasks() -> None:
    async def scenario() -> None:
        bars = (make_bar(START_NS), make_bar(START_NS + MINUTE_NS))
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): bars}, history_delay=0.2))
        port = await bridge.start()
        client = BridgeClient(client_config(port, history_timeout=1))
        await client.connect()
        await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
        await wait_until(lambda: bridge.history_requests.qsize() >= 1)

        await client.close()
        await bridge.stop()
        current = asyncio.current_task()

        def no_other_tasks() -> bool:
            return all(task is current or task.done() for task in asyncio.all_tasks())

        await wait_until(no_other_tasks)
        live = [task for task in asyncio.all_tasks() if task is not current and not task.done()]
        assert live == []

    asyncio.run(scenario())
