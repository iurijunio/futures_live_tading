from datetime import UTC, datetime
from pathlib import Path

import msgspec
import pyarrow as pa
import pytest
from bar_store.batch_write import BatchWriter
from bar_store.config import StorageConfig
from bar_store.storage import MIGRATION_NAME, BarStore, InstanceLock
from bar_store.storage.errors import StorageMigrationError
from bar_store.storage.manifest_io import snapshots
from bar_store.storage.migrations import apply_migrations
from bar_store_sample_data import make_bars
from contracts.bar_files import (
    BARS_SCHEMA,
    LEGACY_STORAGE_VERSION,
    MANIFEST_FILE,
    SCHEMA_VERSION,
    STORAGE_VERSION,
    TABLE_NAMES,
    FileManifest,
    TableName,
    current_files,
    write_parquet,
)
from contracts.bar_store import SCHEMA_VERSION as MESSAGE_VERSION
from contracts.bar_store import BatchDayKey, BatchMark, CommitBatch, ContractKey, StageBars
from contracts.reference import ReferenceData
from support import (
    FIXED_NOW,
    TEST_EXPIRY,
    TEST_SYMBOL,
    SimulatedCrashError,
    final_message,
    session_bars,
    table_rows,
    to_ns,
)


def test_start_creates_the_initial_generation(config: StorageConfig) -> None:
    with BarStore(config) as store:
        manifest = store.manifest

    assert manifest is not None
    assert manifest.storage_version == STORAGE_VERSION
    assert manifest.generation == 1
    assert current_files(config.data_dir) == manifest
    assert MIGRATION_NAME == "0001_initial"
    assert set(snapshots(config.data_dir)) == {1}


def test_unsupported_storage_version_is_refused(config: StorageConfig) -> None:
    manifest = FileManifest(
        schema_version=SCHEMA_VERSION,
        storage_version=STORAGE_VERSION + 1,
        generation=1,
        tables={table: () for table in TABLE_NAMES},
    )

    with pytest.raises(StorageMigrationError, match="unsupported storage version"):
        apply_migrations(config, manifest)


DAILY_ENTRIES = 2
NEW_MONTH_BARS = 3
MIGRATED_GENERATION = 3
NEW_MONTH_GENERATION = 4


def _write_legacy_store(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    daily_entries = [
        (datetime(2026, 4, 1, tzinfo=UTC).date(), datetime(2026, 4, 1, 15, tzinfo=UTC), 100),
        (datetime(2026, 4, 2, tzinfo=UTC).date(), datetime(2026, 4, 2, 15, tzinfo=UTC), 200),
    ]
    daily_paths: list[str] = []
    for index, entry in enumerate(daily_entries):
        relative = f"symbol={TEST_SYMBOL}/year=2026/bars-{index + 1:012d}.parquet"
        target = data_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        values = make_bars([entry])
        values = values.set_column(0, "symbol", pa.array([TEST_SYMBOL] * values.num_rows, type=pa.string()))
        write_parquet(values.cast(BARS_SCHEMA), target)
        daily_paths.append(relative)
    legacy = FileManifest(
        SCHEMA_VERSION,
        LEGACY_STORAGE_VERSION,
        1,
        {table: tuple(daily_paths) if table is TableName.BARS else () for table in TABLE_NAMES},
    )
    payload = msgspec.json.encode(legacy)
    (data_dir / MANIFEST_FILE).write_bytes(payload)
    snaps = data_dir / "generations"
    snaps.mkdir()
    (snaps / "000000000001.json").write_bytes(payload)


def test_legacy_daily_files_store_opens_and_takes_a_new_month(
    config: StorageConfig,
    reference: ReferenceData,
) -> None:
    data_dir = config.data_dir
    _write_legacy_store(data_dir)
    day = datetime(2026, 4, 6, tzinfo=UTC).date()
    store = BarStore(config)
    store.start()
    try:
        assert store.manifest is not None
        assert store.manifest.generation == MIGRATED_GENERATION
        assert store.manifest.storage_version == STORAGE_VERSION
        assert len(store.manifest.tables[TableName.BARS]) == 1
        writer = BatchWriter(store, reference, clock=lambda: FIXED_NOW)
        writer.start()
        try:
            bars = session_bars(day, reference.calendar_groups["equity_index"], count=NEW_MONTH_BARS)
            record = final_message(day, fetched_at=to_ns(FIXED_NOW)).fetch_record
            writer.stage_bars(
                StageBars(
                    MESSAGE_VERSION,
                    "new",
                    day.isoformat(),
                    ContractKey(TEST_SYMBOL, TEST_EXPIRY),
                    record,
                    False,
                    list(bars),
                )
            )
            contract = ContractKey(TEST_SYMBOL, TEST_EXPIRY)
            result = writer.commit_batch(
                CommitBatch(
                    MESSAGE_VERSION,
                    "new",
                    [BatchDayKey(contract, day.isoformat())],
                    [BatchMark(contract, day.isoformat(), record)],
                )
            )
        finally:
            writer.stop()
    finally:
        store.close()
    assert result.generation == NEW_MONTH_GENERATION
    manifest = current_files(data_dir)
    assert manifest is not None
    assert len(manifest.tables[TableName.BARS]) == 1
    assert len(table_rows(data_dir, TableName.BARS)) == DAILY_ENTRIES + NEW_MONTH_BARS


def test_migration_crash_before_manifest_keeps_old_store_and_next_start_finishes(
    config: StorageConfig,
) -> None:
    data_dir = config.data_dir
    _write_legacy_store(data_dir)
    old_manifest = current_files(data_dir)
    old_rows = table_rows(data_dir, TableName.BARS)

    def crash() -> None:
        raise SimulatedCrashError("stopped before the migrated manifest is written")

    with pytest.raises(SimulatedCrashError, match="migrated manifest"):
        BarStore(config, crash_hook=crash).start()

    assert current_files(data_dir) == old_manifest
    assert table_rows(data_dir, TableName.BARS) == old_rows
    with BarStore(config) as store:
        assert store.manifest is not None
        assert store.manifest.storage_version == STORAGE_VERSION
        assert store.manifest.generation == MIGRATED_GENERATION
        assert len(store.manifest.tables[TableName.BARS]) == 1
    assert table_rows(data_dir, TableName.BARS) == old_rows


def test_unknown_version_on_disk_is_wrapped(config: StorageConfig) -> None:
    with BarStore(config):
        pass
    unknown = FileManifest(
        schema_version=SCHEMA_VERSION,
        storage_version=99,
        generation=1,
        tables={table: () for table in TABLE_NAMES},
    )
    (config.data_dir / MANIFEST_FILE).write_bytes(msgspec.json.encode(unknown))

    with pytest.raises(StorageMigrationError, match=r"unsupported storage version.*99"):
        BarStore(config).start()
    with InstanceLock(config.data_dir) as lock:
        assert lock.is_locked
