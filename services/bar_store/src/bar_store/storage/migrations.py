from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from contracts.bar_files import (
    LEGACY_STORAGE_VERSION,
    MANIFEST_FILE,
    SCHEMA_VERSION,
    STORAGE_VERSION,
    TABLE_NAMES,
    TABLE_SCHEMAS,
    FileManifest,
    ManifestError,
    TableName,
    current_files,
    encode_manifest,
)
from service_kit.logging import log_event

from bar_store.config import StorageConfig
from bar_store.storage.errors import StorageMigrationError
from bar_store.storage.generation_writer import GroupedTable, write_generation
from bar_store.storage.manifest_io import snapshot_path, snapshots, write_manifest, write_snapshot

MIGRATION_NAME = "0001_initial"
GROUPED_MIGRATION_NAME = "0002_grouped_files"


def load_current(config: StorageConfig) -> FileManifest | None:
    """Read the manifest, translating contracts version errors for callers."""
    try:
        return current_files(config.data_dir)
    except ManifestError as exc:
        if "storage version" in str(exc):
            message = f"unsupported storage version in {MANIFEST_FILE}: {exc}"
            raise StorageMigrationError(message) from exc
        raise


def apply_migrations(
    config: StorageConfig,
    current: FileManifest | None,
    crash_hook: Callable[[], None] | None = None,
) -> FileManifest:
    """Create the initial generation, or migrate an older one to the grouped layout."""
    if current is None:
        return _initial(config)
    if current.storage_version == STORAGE_VERSION:
        return current
    if current.storage_version == LEGACY_STORAGE_VERSION:
        return _grouped_files(config, current, crash_hook)
    raise StorageMigrationError(f"unsupported storage version: {current.storage_version}")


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


def _grouped_files(
    config: StorageConfig,
    current: FileManifest,
    crash_hook: Callable[[], None] | None,
) -> FileManifest:
    """Compacts legacy daily bar files and regroups small tables by contract."""
    data_dir = config.data_dir
    updates = _legacy_updates(data_dir, current)
    generation = _next_generation(data_dir, current)
    written = write_generation(data_dir, generation, updates)
    files = {table: tuple(sorted(written[table].paths)) if table in written else () for table in TABLE_NAMES}
    manifest = FileManifest(SCHEMA_VERSION, STORAGE_VERSION, generation, files)
    payload = encode_manifest(manifest, data_dir)
    retries = config.manifest_retries
    delay = config.manifest_retry_delay
    write_snapshot(data_dir, manifest, retries, delay, payload)
    if crash_hook is not None:
        crash_hook()
    keep = snapshot_path(data_dir, generation)
    for _generation, path in snapshots(data_dir).items():
        if path != keep:
            path.unlink(missing_ok=True)
    write_manifest(data_dir, manifest, retries, delay, payload)
    log_event("migration_applied", migration=GROUPED_MIGRATION_NAME, generation=generation)
    return manifest


def _next_generation(data_dir: Path, current: FileManifest) -> int:
    """Pick a generation whose file names cannot overwrite a legacy bar file."""
    used = [current.generation, *snapshots(data_dir).keys()]
    for path in current.tables[TableName.BARS]:
        name = path.rsplit("/", 1)[-1]
        if not name.startswith("bars-") or not name.endswith(".parquet"):
            continue
        number = name[len("bars-") : -len(".parquet")].split("-", 1)[0]
        if number.isdigit():
            used.append(int(number))
    return max(used) + 1


def _legacy_updates(data_dir: Path, current: FileManifest) -> dict[TableName, pa.Table | GroupedTable]:
    updates: dict[TableName, pa.Table | GroupedTable] = {}
    bar_tables = [pq.ParquetFile(data_dir / path).read() for path in current.tables[TableName.BARS]]
    if bar_tables:
        updates[TableName.BARS] = pa.concat_tables(bar_tables)
    for table in TABLE_NAMES:
        if table is TableName.BARS:
            continue
        frames = [pq.ParquetFile(data_dir / path).read() for path in current.tables[table]]
        if frames:
            combined = pa.concat_tables(frames)
        else:
            combined = pa.Table.from_pylist([], schema=TABLE_SCHEMAS[table])
        updates[table] = GroupedTable(_group_by_contract(combined))
    return updates


def _group_by_contract(values: pa.Table) -> dict[tuple[str, str], pa.Table]:
    if values.num_rows == 0:
        return {}
    symbols = values.column("symbol").to_pylist()
    expiries = values.column("expiry").to_pylist()
    groups: dict[tuple[str, str], list[int]] = {}
    for index, (symbol, expiry) in enumerate(zip(symbols, expiries, strict=True)):
        groups.setdefault((str(symbol), str(expiry)), []).append(index)
    return {key: values.take(indices) for key, indices in groups.items()}
