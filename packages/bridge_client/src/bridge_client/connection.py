import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from time import monotonic

from contracts.bridge import (
    PROTOCOL_VERSION,
    BridgeMessage,
    FrameDecoder,
    Heartbeat,
    encode_frame,
)

from bridge_client.config import ClientConfig

READ_SIZE = 65536


class Connection:
    """One TCP connection: framed reads, sends and the heartbeat timer."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        config: ClientConfig,
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.config = config
        self.closed = asyncio.Event()
        self.last_heartbeat = monotonic()
        self.established = False  # set once the bridge has sent Welcome on this connection
        # History bars are validated by HistoryTracker.add_chunk, which fails only that request.
        # Live bars are still validated in LiveFeed.on_bar, inside the read loop, so a bad live
        # bar drops the session.
        self._decoder = FrameDecoder(config.registry, validate_bars=False)

    async def send(self, message: BridgeMessage) -> None:
        self.writer.write(encode_frame(message, self.config.registry))
        await self.writer.drain()

    async def messages(self) -> AsyncIterator[BridgeMessage]:
        while not self.closed.is_set():
            chunk = await self.reader.read(READ_SIZE)
            if not chunk:
                break
            for message in self._decoder.feed(chunk):
                if isinstance(message, Heartbeat):
                    self.last_heartbeat = monotonic()
                yield message

    async def heartbeat_loop(self) -> None:
        while not self.closed.is_set():
            await asyncio.sleep(self.config.heartbeat_interval)
            if self.closed.is_set():
                return
            if monotonic() - self.last_heartbeat >= self.config.heartbeat_timeout:
                await self.close()
                return
            await self.send(Heartbeat(PROTOCOL_VERSION))

    async def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        self.writer.close()
        with suppress(ConnectionError, OSError):  # swallow: the peer may have closed the socket
            await self.writer.wait_closed()
