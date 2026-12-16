import asyncio
from types import SimpleNamespace

import pytest
from history_backfill.store import NatsBus, StoreUnreachableError
from nats.errors import NoRespondersError

CLIENTS_AFTER_RECONNECT = 2


class FakeNatsClient:
    def __init__(self) -> None:
        self.requests: list[tuple[str, bytes, float | None]] = []
        self.published: list[tuple[str, bytes]] = []
        self.flushes = 0
        self.drained = False
        self.is_closed = False

    async def request(self, subject: str, payload: bytes, timeout: float | None = None) -> object:
        self.requests.append((subject, payload, timeout))
        return SimpleNamespace(data=b"reply")

    async def publish(self, subject: str, payload: bytes) -> None:
        self.published.append((subject, payload))

    async def flush(self) -> None:
        self.flushes += 1

    async def drain(self) -> None:
        self.drained = True


def test_bus_connects_requests_publishes_and_drains(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        client = FakeNatsClient()

        async def connect(_url: str) -> FakeNatsClient:
            return client

        monkeypatch.setattr("history_backfill.store.nats_bus.nats.connect", connect)
        bus = NatsBus("nats://127.0.0.1:4222", 1.5)
        await bus.connect()

        assert await bus.request("bar_store.write", b"request") == b"reply"
        await bus.publish("alerts.history_backfill", b"alert")
        await bus.close()

        assert client.requests == [("bar_store.write", b"request", 1.5)]
        assert client.published == [("alerts.history_backfill", b"alert")]
        assert client.flushes == 1
        assert client.drained
        assert bus.client is None

    asyncio.run(scenario())


def test_connect_reuses_an_open_or_reconnecting_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        created: list[FakeNatsClient] = []

        async def connect(_url: str) -> FakeNatsClient:
            client = FakeNatsClient()
            created.append(client)
            return client

        monkeypatch.setattr("history_backfill.store.nats_bus.nats.connect", connect)
        bus = NatsBus("nats://127.0.0.1:4222", 1.5)
        await bus.connect()
        await bus.connect()
        assert len(created) == 1
        assert bus.client is created[0]

    asyncio.run(scenario())


def test_connect_replaces_a_closed_client(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        created: list[FakeNatsClient] = []

        async def connect(_url: str) -> FakeNatsClient:
            client = FakeNatsClient()
            created.append(client)
            return client

        monkeypatch.setattr("history_backfill.store.nats_bus.nats.connect", connect)
        bus = NatsBus("nats://127.0.0.1:4222", 1.5)
        await bus.connect()
        first = created[0]
        first.is_closed = True
        await bus.connect()
        assert len(created) == CLIENTS_AFTER_RECONNECT
        assert bus.client is created[1]

    asyncio.run(scenario())


def test_transport_errors_become_store_unreachable_with_the_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        class FailingClient(FakeNatsClient):
            async def request(self, subject: str, payload: bytes, timeout: float | None = None) -> object:
                raise NoRespondersError("nats: no responders available for request")

        async def connect(_url: str) -> FailingClient:
            return FailingClient()

        monkeypatch.setattr("history_backfill.store.nats_bus.nats.connect", connect)
        bus = NatsBus("nats://127.0.0.1:4222", 1.5)
        await bus.connect()

        with pytest.raises(StoreUnreachableError) as raised:
            await bus.request("bar_store.status", b"request")

        assert isinstance(raised.value.__cause__, NoRespondersError)

    asyncio.run(scenario())


def test_bus_without_a_connection_fails_loudly() -> None:
    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="not connected"):
            await NatsBus("nats://127.0.0.1:4222", 1.0).request("bar_store.write", b"request")

    asyncio.run(scenario())
