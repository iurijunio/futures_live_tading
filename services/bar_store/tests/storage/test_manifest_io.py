from pathlib import Path

import pytest
from bar_store.config import StorageConfig
from bar_store.storage.manifest_io import write_manifest
from contracts.bar_files import (
    SCHEMA_VERSION,
    STORAGE_VERSION,
    TABLE_NAMES,
    FileManifest,
    current_files,
)

REPLACE_CALLS = 2


def test_manifest_switch_retries_a_transient_failure(
    config: StorageConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = FileManifest(
        schema_version=SCHEMA_VERSION,
        storage_version=STORAGE_VERSION,
        generation=1,
        tables={table: () for table in TABLE_NAMES},
    )
    original = Path.replace
    calls: list[Path] = []

    def flaky_replace(source: Path, target: Path) -> None:
        calls.append(target)
        if len(calls) == 1:
            raise OSError("reader holds the manifest")
        original(source, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)

    write_manifest(config.data_dir, manifest, 3, 0.0)

    assert current_files(config.data_dir) == manifest
    assert len(calls) == REPLACE_CALLS
