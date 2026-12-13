from __future__ import annotations

from collections.abc import Callable, Mapping

import pyarrow as pa
from contracts.bar_files import (
    SCHEMA_VERSION,
    STORAGE_VERSION,
    FileManifest,
    TableName,
)
from service_kit.logging import log_event

from bar_store.config import StorageConfig
from bar_store.storage.errors import StorageError
from bar_store.storage.generation_writer import bar_group, write_generation, write_replacement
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
            self.manifest = apply_migrations(self.config, current)
            self.deleter.retry()
            log_event("storage_started", generation=self.manifest.generation)
            return self.manifest
        except Exception:
            self.lock.release()
            self.manifest = None
            raise

    def commit(
        self,
        updates: Mapping[TableName, pa.Table],
        *,
        replace_bar_groups: bool = True,
        bar_replacements: Mapping[str, pa.Table] | None = None,
    ) -> FileManifest:
        if self.manifest is None:
            raise StorageError("the store must be started before a commit")
        generation = self.manifest.generation + 1
        files = {table: tuple(paths) for table, paths in self.manifest.tables.items()}
        for index, (old_path, values) in enumerate((bar_replacements or {}).items()):
            new_path = write_replacement(self.config.data_dir, generation, old_path, values, index)
            files[TableName.BARS] = tuple(
                new_path if path == old_path else path for path in files[TableName.BARS]
            )
        for table, paths in write_generation(self.config.data_dir, generation, updates).items():
            if table is TableName.BARS and replace_bar_groups:
                touched = {bar_group(path) for path in paths}
                kept = tuple(old for old in files[table] if bar_group(old) not in touched)
                files[table] = tuple(sorted(kept + paths))
            elif table is TableName.BARS:
                files[table] = tuple(sorted(files[table] + paths))
            else:
                files[table] = paths
        manifest = FileManifest(SCHEMA_VERSION, STORAGE_VERSION, generation, files)
        retries = self.config.manifest_retries
        delay = self.config.manifest_retry_delay
        write_snapshot(self.config.data_dir, manifest, retries, delay)
        if self.crash_hook is not None:
            self.crash_hook()
        write_manifest(self.config.data_dir, manifest, retries, delay)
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
