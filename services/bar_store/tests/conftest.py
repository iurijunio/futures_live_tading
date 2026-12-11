from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from bar_store.batch_write import BatchWriter
from bar_store.bus import BusHandlers
from bar_store.config import StorageConfig
from bar_store.status_report import StatusReader
from bar_store.storage import BarStore
from contracts.reference import ReferenceData, load_reference
from support import FIXED_NOW, FakeBus, ServiceBundle, make_market


@pytest.fixture
def config(tmp_path: Path) -> StorageConfig:
    return StorageConfig(
        data_dir=tmp_path / "data",
        keep_generations=3,
        manifest_retries=2,
        manifest_retry_delay=0.0,
    )


@pytest.fixture
def market_dir(tmp_path: Path) -> Path:
    return make_market(tmp_path / "market")


@pytest.fixture
def reference(market_dir: Path) -> ReferenceData:
    return load_reference(market_dir)


@pytest.fixture
def service(config: StorageConfig, reference: ReferenceData) -> Iterator[ServiceBundle]:
    store = BarStore(config)
    store.start()
    writer = BatchWriter(store, reference, clock=lambda: FIXED_NOW)
    writer.start()
    handlers = BusHandlers(writer, StatusReader(store, reference))
    bundle = ServiceBundle(store=store, writer=writer, handlers=handlers, bus=FakeBus(handlers))
    try:
        yield bundle
    finally:
        writer.stop()
        store.close()
