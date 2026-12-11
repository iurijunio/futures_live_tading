import msgspec
import pytest
from bar_store.config import StorageConfig
from bar_store.storage import MIGRATION_NAME, BarStore, InstanceLock
from bar_store.storage.errors import StorageMigrationError
from bar_store.storage.manifest_io import snapshots
from bar_store.storage.migrations import apply_migrations
from contracts.bar_files import (
    MANIFEST_FILE,
    SCHEMA_VERSION,
    STORAGE_VERSION,
    TABLE_NAMES,
    FileManifest,
    current_files,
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
        storage_version=2,
        generation=1,
        tables={table: () for table in TABLE_NAMES},
    )

    with pytest.raises(StorageMigrationError, match="unsupported storage version"):
        apply_migrations(config, manifest)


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
