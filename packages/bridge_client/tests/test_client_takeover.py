import asyncio

import pytest
from bridge_client import BridgeClient, BridgeClientError, FakeBridge, FakeConfig, SessionLostEvent
from sample_data import EXPIRY, MINUTE_NS, START_NS, SYMBOL, client_config, make_bar

SLOW_REPLY_SECONDS = 0.3
TAKEOVER_DELAY_SECONDS = 0.05
EVENT_TIMEOUT = 1.0


async def next_session_lost(client: BridgeClient) -> SessionLostEvent:
    while True:
        event = await asyncio.wait_for(client.events.get(), EVENT_TIMEOUT)
        if isinstance(event, SessionLostEvent):
            return event


def test_second_client_takes_the_session_and_first_client_logs_it() -> None:
    async def scenario() -> None:
        config = FakeConfig(
            history={(SYMBOL, EXPIRY): (make_bar(START_NS),)},
            history_delay=SLOW_REPLY_SECONDS,
        )
        bridge = FakeBridge(config)
        port = await bridge.start()
        # A long reconnect delay keeps the first client from taking the session back during the test.
        first = BridgeClient(client_config(port, history_timeout=2.0, reconnect_base_delay=5.0))
        second = BridgeClient(client_config(port, history_timeout=2.0))
        try:
            await first.connect()
            in_flight = asyncio.create_task(first.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS))
            await asyncio.sleep(TAKEOVER_DELAY_SECONDS)
            await second.connect()

            with pytest.raises(BridgeClientError, match="connection lost"):
                await in_flight
            lost = await next_session_lost(first)
            assert lost.reconnects == 0
            assert "one client at a time" in lost.detail

            result = await second.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
            assert [bar.ts for bar in result] == [START_NS]
        finally:
            await first.close()
            await second.close()
            await bridge.stop()

    asyncio.run(scenario())
