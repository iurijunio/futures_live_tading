from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath

import msgspec

SCHEMA_VERSION = 1
STORAGE_VERSION = 2
LEGACY_STORAGE_VERSION = 1
SUPPORTED_STORAGE_VERSIONS = (LEGACY_STORAGE_VERSION, STORAGE_VERSION)
MANIFEST_FILE = "manifest.json"


class TableName(StrEnum):
    BARS = "bars"
    FETCH_RECORDS = "fetch_records"
    CORRECTIONS = "corrections"
    LOAD_LOG = "load_log"
    FINAL_MARKS = "final_marks"
    KNOWN_GAPS = "known_gaps"


TABLE_NAMES = tuple(TableName)


class FileManifest(msgspec.Struct, frozen=True):
    schema_version: int
    storage_version: int
    generation: int
    tables: dict[TableName, tuple[str, ...]]


class ManifestError(ValueError):
    """The manifest is malformed or uses an unsupported format."""


def current_files(data_dir: Path) -> FileManifest | None:
    """Return the manifest's current file lists, or None before the first commit."""
    manifest_path = data_dir / MANIFEST_FILE
    try:
        payload = manifest_path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ManifestError(f"cannot read manifest {manifest_path}: {exc}") from exc
    return decode_manifest(payload, data_dir)


def encode_manifest(manifest: FileManifest, data_dir: Path | None = None) -> bytes:
    validate_manifest(manifest, data_dir)
    return msgspec.json.encode(manifest)


def decode_manifest(payload: bytes, data_dir: Path | None = None) -> FileManifest:
    try:
        manifest = msgspec.json.decode(payload, type=FileManifest)
    except msgspec.DecodeError as exc:
        raise ManifestError(f"invalid manifest JSON: {exc}") from exc
    validate_manifest(manifest, data_dir)
    return manifest


def validate_manifest(manifest: FileManifest, data_dir: Path | None = None) -> None:
    if manifest.schema_version != SCHEMA_VERSION:
        raise ManifestError(f"unknown manifest schema version: {manifest.schema_version}")
    if manifest.storage_version not in SUPPORTED_STORAGE_VERSIONS:
        raise ManifestError(f"unsupported storage version: {manifest.storage_version}")
    if manifest.generation < 1:
        raise ManifestError(f"generation must be positive: {manifest.generation}")
    if set(manifest.tables) != set(TABLE_NAMES):
        raise ManifestError("manifest must list every table exactly once")
    root = data_dir.resolve() if data_dir is not None else None
    resolved_dirs: dict[str, Path] = {}
    for table, files in manifest.tables.items():
        _check_files(table, files, root, resolved_dirs)


def _check_files(
    table: TableName,
    files: tuple[str, ...],
    root: Path | None,
    resolved_dirs: dict[str, Path],
) -> None:
    seen: set[str] = set()
    for path in files:
        _check_path(table, path, root, resolved_dirs)
        if path in seen:
            raise ManifestError(f"duplicate {table} file: {path}")
        seen.add(path)


def _check_path(
    table: TableName,
    path: str,
    root: Path | None,
    resolved_dirs: dict[str, Path],
) -> None:
    parts = PurePosixPath(path).parts
    invalid = (
        not path
        or "\\" in path
        or PurePosixPath(path).is_absolute()
        or bool(PureWindowsPath(path).drive)
        or any(part in (".", "..") for part in parts)
    )
    if invalid:
        raise ManifestError(f"invalid {table} file path: {path!r}")
    if root is None:
        return
    _check_resolved_path(table, path, parts, root, resolved_dirs)


def _check_resolved_path(
    table: TableName,
    path: str,
    parts: tuple[str, ...],
    root: Path,
    resolved_dirs: dict[str, Path],
) -> None:
    parent_key = "/".join(parts[:-1])
    resolved_parent = resolved_dirs.get(parent_key)
    if resolved_parent is None:
        try:
            resolved_parent = (root / parent_key).resolve() if parent_key else root
        except OSError as exc:
            raise ManifestError(f"cannot resolve {table} file {path!r}: {exc}") from exc
        resolved_dirs[parent_key] = resolved_parent
    if not resolved_parent.is_relative_to(root):
        raise ManifestError(f"{table} file escapes the data folder: {path!r}")
    target = resolved_parent / parts[-1]
    if data_dir_is_link(target):
        try:
            resolved = target.resolve()
        except OSError as exc:
            raise ManifestError(f"cannot resolve {table} file {path!r}: {exc}") from exc
        if not resolved.is_relative_to(root):
            raise ManifestError(f"{table} file escapes the data folder: {path!r}")


def data_dir_is_link(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return False
