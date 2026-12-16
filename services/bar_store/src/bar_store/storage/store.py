from __future__ import annotations

from collections.abc import Callable, Mapping

import pyarrow as pa
from contracts.bar_files import (
    SCHEMA_VERSION,
    STORAGE_VERSION,
    FileManifest,
    TableName,
    encode_manifest,
)
from service_kit.logging import log_event

from bar_store.config import StorageConfig
from bar_store.storage.errors import StorageError
from bar_store.storage.generation_writer import (
    GroupedBars,
    GroupedTable,
    bar_group,
    small_group,
    write_generation,
)
from bar_store.storage.instance_lock import InstanceLock
from bar_store.storage.manifest_io import write_manifest, write_snapshot
from bar_store.storage.migrations import apply_migrations, load_current
from bar_store.storage.retention import DeferredDeleter, cleanup_unused_files


class BarStore:
    """Writes complete generations behind a single-instance lock."""

    def __init__(
        self,
        config: StorageConfig,
        *,
        crash_hook: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.lock = InstanceLock(config.data_dir)
        self.deleter = DeferredDeleter(config.data_dir)
        self.crash_hook = crash_hook
        self.manifest: FileManifest | None = None

    def start(self) -> FileManifest:
        self.lock.acquire(timeout=self.config.lock_timeout)
        try:
            current = load_current(self.config)
            cleanup_unused_files(self.config.data_dir, current, self.deleter, self.config.keep_generations)
            migrated = apply_migrations(self.config, current, self.crash_hook)
            if migrated != current:
                cleanup_unused_files(
                    self.config.data_dir, migrated, self.deleter, self.config.keep_generations
                )
            self.manifest = migrated
            self.deleter.retry()
            log_event("storage_started", generation=self.manifest.generation)
            return self.manifest
        except Exception:
            self.lock.release()
            self.manifest = None
            raise

    def commit(
        self,
        updates: Mapping[TableName, pa.Table | GroupedTable | GroupedBars],
        *,
        replace_bar_groups: bool = True,
    ) -> FileManifest:
        if self.manifest is None:
            raise StorageError("the store must be started before a commit")
        generation = self.manifest.generation + 1
        files = {table: tuple(paths) for table, paths in self.manifest.tables.items()}
        for table, written in write_generation(self.config.data_dir, generation, updates).items():
            if table is TableName.BARS and replace_bar_groups:
                touched = {bar_group(path) for path in written.paths}
                kept = tuple(old for old in files[table] if bar_group(old) not in touched)
                files[table] = tuple(sorted(kept + written.paths))
            elif table is TableName.BARS:
                files[table] = tuple(sorted(files[table] + written.paths))
            elif written.groups is not None:
                touched = written.groups
                kept = tuple(old for old in files[table] if small_group(old, table) not in touched)
                files[table] = tuple(sorted(kept + written.paths))
            else:
                files[table] = written.paths
        manifest = FileManifest(SCHEMA_VERSION, STORAGE_VERSION, generation, files)
        retries = self.config.manifest_retries
        delay = self.config.manifest_retry_delay
        payload = encode_manifest(manifest, self.config.data_dir)
        write_snapshot(self.config.data_dir, manifest, retries, delay, payload)
        if self.crash_hook is not None:
            self.crash_hook()
        write_manifest(self.config.data_dir, manifest, retries, delay, payload)
        self.manifest = manifest
        cleanup_unused_files(self.config.data_dir, manifest, self.deleter, self.config.keep_generations)
        log_event(
            "generation_committed",
            generation=generation,
            files=sum(len(group) for group in files.values()),
        )
        return manifest

    def current(self) -> FileManifest:
        manifest = load_current(self.config)
        if manifest is None:
            raise StorageError("no committed generation exists")
        return manifest

    def close(self) -> None:
        self.lock.release()
        self.manifest = None

    def __enter__(self) -> BarStore:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
