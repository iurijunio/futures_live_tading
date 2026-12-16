import asyncio
from functools import partial

from contracts.bars import BarMessage
from contracts.bridge import (
    PROTOCOL_VERSION,
    Bar,
    BridgeErrorCode,
    BridgeMessage,
    Error,
    FeedStatus,
    Hello,
    HistoryChunk,
    HistoryEnd,
    HistoryRequest,
    LateTick,
    Subscribe,
    Subscribed,
    Unsubscribe,
    Welcome,
)

from bridge_client.config import ClientConfig
from bridge_client.connection import Connection
from bridge_client.errors import (
    BridgeClientError,
    BridgeTimeoutError,
    ConnectionRejectedError,
    HistoryIncompleteError,
)
from bridge_client.events import BridgeErrorEvent, BridgeEvent, SessionLostEvent
from bridge_client.history import HistoryTracker
from bridge_client.live import LiveFeed, Subscription
from bridge_client.recovery import Recovery


class BridgeClient:
    """Asyncio client with automatic reconnect and history-based recovery."""

    def __init__(self, config: ClientConfig) -> None:
        self.config = config
        self.events: asyncio.Queue[BridgeEvent] = asyncio.Queue()
        self.reconnect_delays: list[float] = []
        self.reconnects = 0
        self._connection: Connection | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        self._recovery_tasks: set[asyncio.Task[None]] = set()
        self._welcome: asyncio.Future[None] | None = None
        self._history = HistoryTracker(self.config.registry)
        self._live = LiveFeed(self.events, self.config.registry)
        self._next_request_id = 1
        self.last_history_chunk_count = 0
        self._retry_delay = config.reconnect_base_delay
        self._running = False

    async def connect(self) -> None:
        if self._running:
            return
        self._running = True
        try:
            await self._open()
            await self._await_welcome()
        except (OSError, BridgeClientError):
            self._running = False
            await self._discard_connection()
            raise

    async def close(self) -> None:
        self._running = False
        tasks = [self._reconnect_task, self._heartbeat_task, self._reader_task]
        tasks.extend(self._recovery_tasks)
        pending = [task for task in tasks if task is not None]
        for task in pending:
            task.cancel()
        if self._connection is not None:
            await self._connection.close()
        await asyncio.gather(*pending, return_exceptions=True)
        self._reader_task = None
        self._heartbeat_task = None
        self._reconnect_task = None

    async def history(
        self,
        symbol: str,
        expiry: str,
        start: int,
        end: int,
    ) -> tuple[BarMessage, ...]:
        connection = self._require_connection()
        request_id = self._new_request_id()
        future = self._history.start(request_id)
        try:
            await connection.send(HistoryRequest(PROTOCOL_VERSION, request_id, symbol, expiry, start, end))
            bars = await asyncio.wait_for(future, self.config.history_timeout)
            self.last_history_chunk_count = self._history.last_chunk_count
            return bars
        except TimeoutError as exc:
            raise BridgeTimeoutError(f"history {request_id}") from exc
        finally:
            self._history.discard(request_id)

    async def subscribe(
        self,
        symbol: str,
        expiry: str,
        since: int | None = None,
    ) -> None:
        connection = self._require_connection()
        self._live.subscriptions.remove(symbol, expiry)
        subscription = self._add_subscription(symbol, expiry, since)
        await connection.send(Subscribe(PROTOCOL_VERSION, subscription.request_id, symbol, expiry))

    async def unsubscribe(self, symbol: str, expiry: str) -> None:
        connection = self._require_connection()
        if self._live.subscriptions.remove(symbol, expiry) is not None:
            await connection.send(Unsubscribe(PROTOCOL_VERSION, symbol, expiry))

    def _new_request_id(self) -> int:
        request_id = self._next_request_id
        self._next_request_id += 1
        return request_id

    def _add_subscription(self, symbol: str, expiry: str, since: int | None) -> Subscription:
        origin = since if since is not None else self.config.clock()
        subscription = Subscription(symbol, expiry, self._new_request_id(), origin, since)
        self._live.subscriptions.add(subscription)
        return subscription

    def _require_connection(self) -> Connection:
        if self._connection is None or self._connection.closed.is_set():
            raise BridgeClientError("bridge is not connected")
        return self._connection

    async def _open(self) -> None:
        try:
            reader, writer = await asyncio.open_connection(self.config.host, self.config.port)
        except OSError as exc:
            raise BridgeClientError(f"cannot connect to {self.config.host}:{self.config.port}") from exc
        connection = Connection(reader, writer, self.config)
        self._connection = connection
        self._welcome = asyncio.get_running_loop().create_future()
        self._reader_task = asyncio.create_task(self._read_loop(connection))
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(connection))
        await connection.send(Hello(PROTOCOL_VERSION, self.config.token))

    async def _await_welcome(self) -> None:
        if self._welcome is None:
            raise BridgeClientError("connection has no handshake")
        try:
            await asyncio.wait_for(self._welcome, self.config.connect_timeout)
        except TimeoutError as exc:
            raise BridgeTimeoutError("welcome") from exc

    async def _read_loop(self, connection: Connection) -> None:
        try:
            async for message in connection.messages():
                if isinstance(message, Welcome):
                    connection.established = True
                self._handle_message(message)
        except (BridgeClientError, ValueError) as exc:
            self._emit_error(BridgeErrorCode.REQUEST_FAILED, str(exc))
        except (ConnectionError, OSError):
            pass  # swallow: the read loop handles a dead connection by reconnecting
        finally:
            await self._connection_lost(connection)

    async def _heartbeat_loop(self, connection: Connection) -> None:
        try:
            await connection.heartbeat_loop()
        except (ConnectionError, OSError) as exc:
            self._emit_error(BridgeErrorCode.REQUEST_FAILED, str(exc))
            await connection.close()

    async def _connection_lost(self, connection: Connection) -> None:
        if self._running and self._connection is connection and connection.established:
            self.events.put_nowait(
                SessionLostEvent(
                    self.reconnects,
                    "session lost; the bridge closed it (it serves one client at a time)",
                )
            )
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None
        if self._connection is connection:
            self._connection = None
        await connection.close()
        self._history.fail_all(BridgeClientError("bridge connection lost"))
        if self._running and self._reconnect_task is None:
            self._reconnect_task = asyncio.create_task(self._reconnect_loop())

    async def _reconnect_loop(self) -> None:
        try:
            while self._running:
                self.reconnect_delays.append(self._retry_delay)
                await asyncio.sleep(self._retry_delay)
                try:
                    await self._open()
                    await self._await_welcome()
                except (OSError, BridgeClientError):
                    await self._discard_connection()
                    self._retry_delay = min(self._retry_delay * 2, self.config.reconnect_max_delay)
                    continue
                self._retry_delay = self.config.reconnect_base_delay
                self.reconnects += 1
                await self._restore_subscriptions()
                return
        finally:
            self._reconnect_task = None

    async def _discard_connection(self) -> None:
        tasks = [self._reader_task, self._heartbeat_task]
        pending = [task for task in tasks if task is not None]
        for task in pending:
            task.cancel()
        if self._connection is not None:
            await self._connection.close()
        await asyncio.gather(*pending, return_exceptions=True)
        self._reader_task = None
        self._heartbeat_task = None
        self._connection = None

    async def _restore_subscriptions(self) -> None:
        connection = self._require_connection()
        for subscription in self._live.subscriptions.all():
            self._live.set_recovery_start(subscription, self._live.next_start(subscription))
            await connection.send(
                Subscribe(
                    PROTOCOL_VERSION,
                    subscription.request_id,
                    subscription.symbol,
                    subscription.expiry,
                )
            )

    def _handle_message(self, message: BridgeMessage) -> None:
        if isinstance(message, Welcome):
            self._resolve_welcome()
        elif isinstance(message, Error):
            self._handle_error(message)
        elif isinstance(message, HistoryChunk):
            self._report_history_issue(self._history.add_chunk(message))
        elif isinstance(message, HistoryEnd):
            self._report_history_issue(self._history.finish(message))
        elif isinstance(message, Subscribed):
            self._handle_subscribed(message)
        elif isinstance(message, Bar):
            self._live.on_bar(message)
        elif isinstance(message, LateTick):
            self._live.on_late_tick(message)
        elif isinstance(message, FeedStatus):
            self._live.on_feed_status(message)

    def _resolve_welcome(self) -> None:
        if self._welcome is not None and not self._welcome.done():
            self._welcome.set_result(None)

    def _handle_error(self, message: Error) -> None:
        if message.request_id is not None:
            self._history.fail(message.request_id, message.code, message.detail)
        else:
            error = ConnectionRejectedError(message.code, message.detail)
            if self._welcome is not None and not self._welcome.done():
                self._welcome.set_exception(error)
        self._emit_error(message.code, message.detail, message.request_id)

    def _handle_subscribed(self, message: Subscribed) -> None:
        subscription = self._live.subscriptions.get(message.symbol, message.expiry)
        if subscription is None or subscription.recovering or subscription.start is None:
            return
        task = asyncio.create_task(self._recover(subscription))
        self._recovery_tasks.add(task)
        task.add_done_callback(partial(self._recovery_done, subscription))

    async def _recover(self, subscription: Subscription) -> None:
        start = self._live.start_recovery(subscription)
        if start is None:
            return
        fetch = partial(self.history, subscription.symbol, subscription.expiry)
        recovery = Recovery(
            fetch,
            self.config.clock,
            self.config.recovery_retries,
            self.config.recovery_retry_delay,
            self.config.registry,
        )
        outcome = await recovery.run(start)
        self._live.end_recovery(subscription, outcome.bars, outcome.gap, outcome.detail)

    def _report_history_issue(self, error: HistoryIncompleteError | None) -> None:
        if error is not None:
            self._emit_error(BridgeErrorCode.REQUEST_FAILED, str(error), error.request_id)

    def _recovery_done(self, subscription: Subscription, task: asyncio.Task[None]) -> None:
        self._recovery_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is None:
            return
        self._emit_error(BridgeErrorCode.REQUEST_FAILED, str(error))
        self._live.end_recovery(subscription, (), (subscription.origin, self.config.clock()), str(error))

    def _emit_error(self, code: BridgeErrorCode, detail: str, request_id: int | None = None) -> None:
        self.events.put_nowait(BridgeErrorEvent(code, detail, request_id))
