import asyncio

import msgspec
import pytest
from bridge_client import BridgeClient, BridgeClientError, FakeBridge, FakeConfig
from bridge_client.fake import FakeConnection
from contracts.bridge import PROTOCOL_VERSION, HistoryChunk, HistoryEnd, HistoryRequest
from sample_data import EXPIRY, MINUTE_NS, START_NS, SYMBOL, client_config, make_bar

BAD_EXPIRY = "2027-06"
OFF_GRID_PRICE = 2_050_010  # 20500.10 is not on the 0.25 tick grid of MNQ


class RawReplyBridge(FakeBridge):
    """Answers `BAD_EXPIRY` with a frame whose bar fails validation.

    The encoder of the fake would refuse such a bar, so the frame is written raw, the way a
    peer that does not validate its bars would send it.
    """

    async def _answer_history(self, connection: FakeConnection, message: HistoryRequest) -> None:
        if message.expiry != BAD_EXPIRY:
            await super()._answer_history(connection, message)
            return
        bad_bar = make_bar(message.start, price=OFF_GRID_PRICE)
        payload = msgspec.json.encode(HistoryChunk(PROTOCOL_VERSION, message.request_id, [bad_bar]))
        connection.writer.write(len(payload).to_bytes(4, "big") + payload)
        await connection.writer.drain()
        await connection.send(
            HistoryEnd(PROTOCOL_VERSION, message.request_id, 1, message.start, message.start)
        )


async def started_client(bridge: FakeBridge) -> BridgeClient:
    port = await bridge.start()
    client = BridgeClient(client_config(port))
    await client.connect()
    return client


def test_invalid_bar_fails_only_its_request_and_keeps_the_session() -> None:
    async def scenario() -> None:
        bridge = RawReplyBridge(FakeConfig(history={(SYMBOL, EXPIRY): (make_bar(START_NS),)}))
        client = await started_client(bridge)
        try:
            with pytest.raises(BridgeClientError, match="invalid bar"):
                await client.history(SYMBOL, BAD_EXPIRY, START_NS, START_NS + MINUTE_NS)
            result = await client.history(SYMBOL, EXPIRY, START_NS, START_NS + MINUTE_NS)
            assert [bar.ts for bar in result] == [START_NS]
            assert len(bridge.connections) == 1
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())
