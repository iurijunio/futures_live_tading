from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

from bar_store.config import StorageConfig
from bar_store.storage import BarStore
from bar_store.storage.manifest_io import snapshots
from bar_store_sample_data import tables_with_bars


def _generation(path: Path) -> int:
    return int(path.stem.split("-")[1])


def test_three_generations_are_kept(config: StorageConfig) -> None:
    small = replace(config, keep_generations=3)

    with BarStore(small) as store:
        for price in (100, 101, 102, 103):
            store.commit(tables_with_bars([(date(2026, 6, 1), datetime(2026, 6, 1, tzinfo=UTC), price)]))

    files = {_generation(path) for path in small.data_dir.rglob("bars-*.parquet")}
    assert files == {3, 4, 5}
    assert set(snapshots(small.data_dir)) == {3, 4, 5}
