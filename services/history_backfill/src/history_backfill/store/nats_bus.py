from __future__ import annotations

import nats
from nats.aio.client import Client

from history_backfill.store.errors import STORE_TRANSPORT_ERRORS, StoreUnreachableError


class NatsBus:
    """Request/reply and publish adapter for the NATS subjects the service uses."""

    def __init__(self, url: str, timeout: float) -> None:
        self.url = url
        self.timeout = timeout
        self.client: Client | None = None

    async def connect(self, **options: object) -> None:
        if self.client is not None and not self.client.is_closed:
            return
        self.client = None
        try:
            self.client = await nats.connect(self.url, **options)
        except STORE_TRANSPORT_ERRORS as exc:
            raise StoreUnreachableError(str(exc)) from exc

    async def request(self, subject: str, payload: bytes) -> bytes:
        try:
            message = await self._require_client().request(subject, payload, timeout=self.timeout)
        except STORE_TRANSPORT_ERRORS as exc:
            raise StoreUnreachableError(str(exc)) from exc
        return message.data

    async def publish(self, subject: str, payload: bytes) -> None:
        try:
            client = self._require_client()
            await client.publish(subject, payload)
            await client.flush()
        except STORE_TRANSPORT_ERRORS as exc:
            raise StoreUnreachableError(str(exc)) from exc

    async def close(self) -> None:
        if self.client is not None:
            client = self.client
            self.client = None
            try:
                await client.drain()
            except STORE_TRANSPORT_ERRORS as exc:
                raise StoreUnreachableError(str(exc)) from exc

    def _require_client(self) -> Client:
        if self.client is None:
            raise StoreUnreachableError("NATS bus is not connected")
        return self.client
