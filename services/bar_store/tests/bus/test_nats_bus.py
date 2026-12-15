from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from bar_store.bus import nats_bus
from contracts.subjects import (
    BAR_STORE_BATCH,
    BAR_STORE_LAST_TS,
    BAR_STORE_MARK_FINAL,
    BAR_STORE_STATUS,
    BAR_STORE_WRITE,
)
from support import ServiceBundle

EXPECTED = (
    BAR_STORE_WRITE,
    BAR_STORE_MARK_FINAL,
    BAR_STORE_BATCH,
    BAR_STORE_LAST_TS,
    BAR_STORE_STATUS,
)


class StopServiceError(Exception):
    pass


class FakeClient:
    def __init__(self) -> None:
        self.subjects: list[str] = []
        self.drained = False

    async def subscribe(self, subject: str, cb: Callable[[object], Awaitable[None]]) -> None:
        self.subjects.append(subject)

    async def drain(self) -> None:
        self.drained = True


def test_nats_bus_subscribes_to_every_subject(
    service: ServiceBundle,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeClient()

    async def connect(url: str) -> FakeClient:
        assert url == "nats://127.0.0.1:4222"
        return client

    async def stop(_seconds: float) -> None:
        raise StopServiceError

    monkeypatch.setattr(nats_bus.nats, "connect", connect)
    monkeypatch.setattr(nats_bus.asyncio, "sleep", stop)

    with pytest.raises(StopServiceError):
        asyncio.run(nats_bus.NatsBus(service.handlers, "nats://127.0.0.1:4222").serve())

    assert tuple(client.subjects) == EXPECTED
    assert client.drained is True
