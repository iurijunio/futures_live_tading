from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from contracts.reference import ReferenceData, load_reference
from nats.errors import Error as NatsError
from service_kit.logging import log_event

from bar_store.batch_write import BatchWriter
from bar_store.bus import BusHandlers, NatsBus
from bar_store.config import DEFAULT_CONFIG_FILE, BarStoreConfig, load_config
from bar_store.status_report import StatusReader
from bar_store.storage import BarStore, StorageError

MARKET_DIR = Path(__file__).resolve().parents[4] / "config" / "market"


class BusRunner(Protocol):
    async def serve(self) -> None: ...


BusFactory = Callable[[BusHandlers, str], BusRunner]


def run(
    config_path: Path = DEFAULT_CONFIG_FILE,
    market_dir: Path = MARKET_DIR,
    *,
    bus_factory: BusFactory = NatsBus,
) -> int:
    """Load configuration and reference data first; a bad file stops the service."""
    try:
        config = load_config(config_path)
        reference = load_reference(market_dir)
    except (OSError, ValueError, KeyError) as exc:
        log_event("startup_failed", error=str(exc))
        return 1
    return _serve(config, reference, bus_factory)


def _serve(config: BarStoreConfig, reference: ReferenceData, bus_factory: BusFactory) -> int:
    writer: BatchWriter | None = None
    store = BarStore(config.storage)
    try:
        store.start()
        writer = BatchWriter(store, reference)
        writer.start()
        reader = StatusReader(store, reference)
        bus = bus_factory(BusHandlers(writer, reader), config.bus.nats_url)
        asyncio.run(bus.serve())
    except (StorageError, NatsError, RuntimeError, ValueError) as exc:
        log_event("service_failed", error=str(exc))
        return 1
    finally:
        if writer is not None:
            writer.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
