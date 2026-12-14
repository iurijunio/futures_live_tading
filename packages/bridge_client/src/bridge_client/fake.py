import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from contracts.bars import BarMessage
from contracts.bridge import (
    PROTOCOL_VERSION,
    Bar,
    BridgeErrorCode,
    BridgeMessage,
    Error,
    FeedStatus,
    FrameDecoder,
    Heartbeat,
    Hello,
    HistoryChunk,
    HistoryEnd,
    HistoryRequest,
    LateTick,
    Subscribe,
    Subscribed,
    Welcome,
    encode_frame,
)
from domain.registry import Registry

from bridge_client.config import default_registry

READ_SIZE = 65536
MAX_CHUNK_BARS = 1000
ContractKey = tuple[str, str]
HistoryData = Mapping[ContractKey, Sequence[BarMessage]]


class HistoryBehavior(StrEnum):
    NORMAL = "normal"
    EMPTY = "empty"
    ERROR = "error"
    MISSING_END = "missing_end"
    WRONG_COUNT = "wrong_count"


@dataclass(frozen=True, slots=True)
class FakeConfig:
    token: str = "test-token"
    reject_code: BridgeErrorCode | None = None
    history: HistoryData = field(default_factory=dict)
    behavior: HistoryBehavior = HistoryBehavior.NORMAL
    history_error_code: BridgeErrorCode = BridgeErrorCode.REQUEST_FAILED
    history_delay: float = 0.0
    known_from: str | None = None  # expiries below this YYYY-MM get an unknown_contract error
    fail_history_attempts: int = 0
    fail_reconnect_attempts: int = 0
    disconnect_after: int = 0
    echo_heartbeat: bool = False
    status: FeedStatus | None = None
    late_tick: LateTick | None = None
    live_bars: tuple[Bar, ...] = ()
    subscription_error: BridgeErrorCode | None = None
    registry: Registry = field(default_factory=default_registry)


class FakeConnection:
    """A client connection the test can use to inject bridge messages."""

    def __init__(self, writer: asyncio.StreamWriter, registry: Registry) -> None:
        self.writer = writer
        self.registry = registry
        self.closed = asyncio.Event()

    async def send(self, message: BridgeMessage) -> None:
        self.writer.write(encode_frame(message, self.registry))
        await self.writer.drain()

    async def close(self) -> None:
        if not self.closed.is_set():
            self.closed.set()
            self.writer.close()


class FakeBridge:
    """In-process NinjaTrader stand-in driven by `FakeConfig`."""

    def __init__(self, config: FakeConfig | None = None) -> None:
        self.config = config or FakeConfig()
        self.registry = self.config.registry
        self.port = 0
        self.connections: list[FakeConnection] = []
        self.received: list[BridgeMessage] = []
        self.history_requests: asyncio.Queue[HistoryRequest] = asyncio.Queue()
        self.subscribe_requests: asyncio.Queue[Subscribe] = asyncio.Queue()
        self._server: asyncio.AbstractServer | None = None
        self._drops = 0
        self._hellos = 0
        self._attempts: dict[ContractKey, int] = {}

    async def start(self, host: str = "127.0.0.1", port: int = 0) -> int:  # static-ok: loopback test server
        self._server = await asyncio.start_server(self._handle_client, host, port)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        for connection in self.connections:
            await connection.close()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        connection = FakeConnection(writer, self.registry)
        self.connections.append(connection)
        decoder = FrameDecoder(self.registry)
        try:
            while not connection.closed.is_set():
                chunk = await reader.read(READ_SIZE)
                if not chunk:
                    break
                for message in decoder.feed(chunk):
                    self.received.append(message)
                    if not await self._respond(connection, message):
                        return
        except (ConnectionError, OSError, ValueError):
            pass  # swallow: a peer disconnect is a valid test outcome
        finally:
            await connection.close()

    async def _respond(self, connection: FakeConnection, message: BridgeMessage) -> bool:
        if isinstance(message, Hello):
            return await self._hello(connection, message)
        if isinstance(message, HistoryRequest):
            self.history_requests.put_nowait(message)
            await self._answer_history(connection, message)
        elif isinstance(message, Subscribe):
            self.subscribe_requests.put_nowait(message)
            await self._answer_subscribe(connection, message)
        elif isinstance(message, Heartbeat) and self.config.echo_heartbeat:
            await connection.send(Heartbeat(PROTOCOL_VERSION))
        return True

    async def _hello(self, connection: FakeConnection, message: Hello) -> bool:
        if self.config.reject_code is not None:
            await self._reject(connection, self.config.reject_code)
            return False
        if message.token != self.config.token:
            await self._reject(connection, BridgeErrorCode.BAD_TOKEN)
            return False
        if message.protocol_version != PROTOCOL_VERSION:
            await self._reject(connection, BridgeErrorCode.BAD_VERSION)
            return False
        self._hellos += 1
        if 1 < self._hellos <= 1 + self.config.fail_reconnect_attempts:
            await connection.send(
                Error(PROTOCOL_VERSION, None, BridgeErrorCode.REQUEST_FAILED, "no listener")
            )
            await connection.close()
            return False
        await connection.send(Welcome(PROTOCOL_VERSION))
        self._drops += 1
        if self._drops <= self.config.disconnect_after:
            await connection.close()
            return False
        for previous in self.connections[:-1]:
            await previous.close()
        return True

    async def _reject(self, connection: FakeConnection, code: BridgeErrorCode) -> None:
        await connection.send(Error(PROTOCOL_VERSION, None, code, f"rejected: {code.value}"))
        await connection.close()

    async def _answer_subscribe(self, connection: FakeConnection, message: Subscribe) -> None:
        if self.config.subscription_error is not None:
            await connection.send(
                Error(PROTOCOL_VERSION, message.request_id, self.config.subscription_error, "refused")
            )
            return
        await connection.send(
            Subscribed(PROTOCOL_VERSION, message.request_id, message.symbol, message.expiry)
        )
        if self.config.status is not None:
            await connection.send(self.config.status)
        if self.config.late_tick is not None:
            await connection.send(self.config.late_tick)
        for bar in self.config.live_bars:
            await connection.send(bar)

    async def _answer_history(self, connection: FakeConnection, message: HistoryRequest) -> None:
        if self.config.history_delay:
            await asyncio.sleep(self.config.history_delay)
        if self._unknown(message.expiry):
            await connection.send(
                Error(PROTOCOL_VERSION, message.request_id, BridgeErrorCode.UNKNOWN_CONTRACT, "unknown")
            )
            return
        key = (message.symbol, message.expiry)
        attempts = self._attempts.get(key, 0) + 1
        self._attempts[key] = attempts
        if self.config.behavior is HistoryBehavior.ERROR or attempts <= self.config.fail_history_attempts:
            await connection.send(
                Error(
                    PROTOCOL_VERSION,
                    message.request_id,
                    self.config.history_error_code,
                    "history failed",
                )
            )
            return
        bars = tuple(
            sorted(
                (bar for bar in self.config.history.get(key, ()) if message.start <= bar.ts < message.end),
                key=lambda bar: bar.ts,
            )
        )
        if not bars or self.config.behavior is HistoryBehavior.EMPTY:
            await connection.send(HistoryEnd(PROTOCOL_VERSION, message.request_id, 0, None, None))
            return
        if self.config.behavior is HistoryBehavior.MISSING_END:
            await self._send_chunks(connection, message.request_id, bars)
            return
        await self._send_chunks(connection, message.request_id, bars)
        count = len(bars) + 1 if self.config.behavior is HistoryBehavior.WRONG_COUNT else len(bars)
        await connection.send(
            HistoryEnd(PROTOCOL_VERSION, message.request_id, count, bars[0].ts, bars[-1].ts)
        )

    def _unknown(self, expiry: str) -> bool:
        known_from = self.config.known_from
        return known_from is not None and expiry < known_from

    async def _send_chunks(
        self,
        connection: FakeConnection,
        request_id: int,
        bars: Sequence[BarMessage],
    ) -> None:
        for offset in range(0, len(bars), MAX_CHUNK_BARS):
            chunk = list(bars[offset : offset + MAX_CHUNK_BARS])
            await connection.send(HistoryChunk(PROTOCOL_VERSION, request_id, chunk))
