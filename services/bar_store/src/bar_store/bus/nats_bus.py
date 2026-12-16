from __future__ import annotations

import asyncio
from collections.abc import Callable

import nats
from contracts.subjects import (
    BAR_STORE_BATCH,
    BAR_STORE_LAST_TS,
    BAR_STORE_MARK_FINAL,
    BAR_STORE_STATUS,
    BAR_STORE_WRITE,
)
from nats.aio.client import Client
from nats.aio.msg import Msg
from service_kit.logging import log_event

from bar_store.bus.handlers import BusHandlers

SLEEP_SECONDS = 3600


class NatsBus:
    """Thin request/reply adapter; the handlers do the work off the event loop."""

    def __init__(self, handlers: BusHandlers, url: str) -> None:
        self.handlers = handlers
        self.url = url
        self.client: Client | None = None

    async def serve(self) -> None:
        client = await nats.connect(self.url)
        self.client = client
        await client.subscribe(BAR_STORE_WRITE, cb=self._on_write)
        await client.subscribe(BAR_STORE_MARK_FINAL, cb=self._on_mark_final)
        await client.subscribe(BAR_STORE_BATCH, cb=self._on_batch)
        await client.subscribe(BAR_STORE_LAST_TS, cb=self._on_last_ts)
        await client.subscribe(BAR_STORE_STATUS, cb=self._on_status)
        log_event(
            "bus_connected",
            subjects=[
                BAR_STORE_WRITE,
                BAR_STORE_MARK_FINAL,
                BAR_STORE_BATCH,
                BAR_STORE_LAST_TS,
                BAR_STORE_STATUS,
            ],
        )
        try:
            while True:
                await asyncio.sleep(SLEEP_SECONDS)
        finally:
            await client.drain()
            self.client = None

    async def _on_write(self, message: Msg) -> None:
        await self._reply(message, self.handlers.write)

    async def _on_mark_final(self, message: Msg) -> None:
        await self._reply(message, self.handlers.mark_final)

    async def _on_batch(self, message: Msg) -> None:
        await self._reply(message, self.handlers.batch)

    async def _on_last_ts(self, message: Msg) -> None:
        await self._reply(message, self.handlers.last_ts)

    async def _on_status(self, message: Msg) -> None:
        await self._reply(message, self.handlers.status)

    async def _reply(self, message: Msg, handler: Callable[[bytes], bytes]) -> None:
        payload = await asyncio.to_thread(handler, message.data)
        await message.respond(payload)
