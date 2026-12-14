from __future__ import annotations

import nats
from nats.aio.client import Client


class NatsBus:
    """Request/reply and publish adapter for the NATS subjects the service uses."""

    def __init__(self, url: str, timeout: float) -> None:
        self.url = url
        self.timeout = timeout
        self.client: Client | None = None

    async def connect(self, **options: object) -> None:
        self.client = await nats.connect(self.url, **options)

    async def request(self, subject: str, payload: bytes) -> bytes:
        message = await self._require_client().request(subject, payload, timeout=self.timeout)
        return message.data

    async def publish(self, subject: str, payload: bytes) -> None:
        client = self._require_client()
        await client.publish(subject, payload)
        await client.flush()

    async def close(self) -> None:
        if self.client is not None:
            await self.client.drain()
            self.client = None

    def _require_client(self) -> Client:
        if self.client is None:
            raise RuntimeError("NATS bus is not connected")
        return self.client
