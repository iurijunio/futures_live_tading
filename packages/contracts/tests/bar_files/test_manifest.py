from pathlib import Path

import msgspec
import pytest
from contracts.bar_files import (
    MANIFEST_FILE,
    SCHEMA_VERSION,
    STORAGE_VERSION,
    TABLE_NAMES,
    FileManifest,
    ManifestError,
    TableName,
    current_files,
    decode_manifest,
    encode_manifest,
    validate_manifest,
)


def sample_manifest() -> FileManifest:
    tables = {name: (f"{name.value}/part.parquet",) for name in TABLE_NAMES}
    return FileManifest(
        schema_version=SCHEMA_VERSION,
        storage_version=STORAGE_VERSION,
        generation=3,
        tables=tables,
    )


def manifest_with_bars(path: str) -> FileManifest:
    tables: dict[TableName, tuple[str, ...]] = {name: () for name in TABLE_NAMES}
    tables[TableName.BARS] = (path,)
    return msgspec.structs.replace(sample_manifest(), tables=tables)


def test_manifest_round_trip() -> None:
    manifest = sample_manifest()
    assert decode_manifest(encode_manifest(manifest)) == manifest


def test_missing_manifest_returns_no_list(tmp_path: Path) -> None:
    assert current_files(tmp_path / "missing") is None


def test_current_files_reads_the_manifest(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    manifest = sample_manifest()
    (data_dir / MANIFEST_FILE).write_bytes(encode_manifest(manifest))

    assert current_files(data_dir) == manifest


@pytest.mark.parametrize(
    "path",
    [
        "/bars.parquet",
        "symbol=MNQ/../bars.parquet",
        "symbol\\MNQ\\bars.parquet",
        "C:/evil.parquet",
        "C:evil.parquet",
        "//server/share/bars.parquet",
        "",
    ],
)
def test_unsafe_file_paths_are_rejected(path: str) -> None:
    with pytest.raises(ManifestError, match="invalid bars file path"):
        validate_manifest(manifest_with_bars(path))


def test_duplicate_file_is_rejected() -> None:
    manifest = manifest_with_bars("symbol=MNQ/bars.parquet")
    tables = dict(manifest.tables)
    tables[TableName.BARS] = ("symbol=MNQ/bars.parquet", "symbol=MNQ/bars.parquet")
    with pytest.raises(ManifestError, match="duplicate bars file"):
        validate_manifest(msgspec.structs.replace(manifest, tables=tables))


def test_missing_table_is_rejected() -> None:
    tables = dict(sample_manifest().tables)
    del tables[TableName.KNOWN_GAPS]
    with pytest.raises(ManifestError, match="every table"):
        validate_manifest(msgspec.structs.replace(sample_manifest(), tables=tables))


def test_bad_generation_is_rejected() -> None:
    manifest = msgspec.structs.replace(sample_manifest(), generation=0)
    with pytest.raises(ManifestError, match="generation must be positive"):
        validate_manifest(manifest)


def test_relative_path_inside_data_folder_is_allowed(tmp_path: Path) -> None:
    validate_manifest(sample_manifest(), tmp_path)


def test_path_resolving_outside_data_folder_is_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    outside = tmp_path / "outside"
    data_dir.mkdir()
    outside.mkdir()
    try:
        (data_dir / "link").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")

    manifest = manifest_with_bars("link/bars.parquet")
    with pytest.raises(ManifestError, match="escapes the data folder"):
        validate_manifest(manifest, data_dir)


def test_malformed_json_is_a_typed_error() -> None:
    with pytest.raises(ManifestError, match="invalid manifest JSON"):
        decode_manifest(b"{")


def test_unknown_table_key_is_a_typed_error() -> None:
    data = msgspec.to_builtins(sample_manifest())
    data["tables"]["nope"] = []

    with pytest.raises(ManifestError, match="invalid manifest JSON"):
        decode_manifest(msgspec.json.encode(data))
