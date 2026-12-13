from __future__ import annotations

from contracts.bar_files import (
    MANIFEST_FILE,
    SCHEMA_VERSION,
    STORAGE_VERSION,
    TABLE_NAMES,
    FileManifest,
    ManifestError,
    current_files,
)
from service_kit.logging import log_event

from bar_store.config import StorageConfig
from bar_store.storage.errors import StorageMigrationError
from bar_store.storage.manifest_io import write_manifest, write_snapshot

MIGRATION_NAME = "0001_initial"


def load_current(config: StorageConfig) -> FileManifest | None:
    """Read the manifest, translating contracts version errors for callers."""
    try:
        return current_files(config.data_dir)
    except ManifestError as exc:
        if "storage version" in str(exc):
            message = f"unsupported storage version in {MANIFEST_FILE}: {exc}"
            raise StorageMigrationError(message) from exc
        raise


def apply_migrations(config: StorageConfig, current: FileManifest | None) -> FileManifest:
    """Create the initial generation, or confirm the stored version is supported."""
    if current is None:
        return _initial(config)
    if current.storage_version != STORAGE_VERSION:
        raise StorageMigrationError(f"unsupported storage version: {current.storage_version}")
    return current


def _initial(config: StorageConfig) -> FileManifest:
    manifest = FileManifest(
        schema_version=SCHEMA_VERSION,
        storage_version=STORAGE_VERSION,
        generation=1,
        tables={table: () for table in TABLE_NAMES},
    )
    retries = config.manifest_retries
    delay = config.manifest_retry_delay
    write_snapshot(config.data_dir, manifest, retries, delay)
    write_manifest(config.data_dir, manifest, retries, delay)
    log_event("migration_applied", migration=MIGRATION_NAME, generation=manifest.generation)
    return manifest
