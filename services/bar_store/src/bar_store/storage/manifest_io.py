from __future__ import annotations

import os
from pathlib import Path
from time import sleep

from contracts.bar_files import (
    MANIFEST_FILE,
    FileManifest,
    decode_manifest,
    encode_manifest,
)
from service_kit.logging import log_event

from bar_store.storage.errors import StorageError

SNAPSHOT_DIR = "generations"
TEMP_SUFFIX = ".tmp"


def write_manifest(
    data_dir: Path, manifest: FileManifest, retries: int, delay: float, payload: bytes | None = None
) -> None:
    data = payload if payload is not None else encode_manifest(manifest, data_dir)
    write_atomic(data_dir / MANIFEST_FILE, data, retries, delay)


def write_snapshot(
    data_dir: Path, manifest: FileManifest, retries: int, delay: float, payload: bytes | None = None
) -> None:
    data = payload if payload is not None else encode_manifest(manifest, data_dir)
    write_atomic(snapshot_path(data_dir, manifest.generation), data, retries, delay)


def manifest_temp_files(data_dir: Path) -> tuple[Path, ...]:
    """Return manifest temp files left by a crash between write and replace."""
    return tuple(sorted(data_dir.glob(f"{MANIFEST_FILE}.*{TEMP_SUFFIX}")))


def snapshot_path(data_dir: Path, generation: int) -> Path:
    return data_dir / SNAPSHOT_DIR / f"{generation:012d}.json"


def snapshots(data_dir: Path) -> dict[int, Path]:
    folder = data_dir / SNAPSHOT_DIR
    if not folder.exists():
        return {}
    result: dict[int, Path] = {}
    for path in folder.glob("*.json"):
        try:
            generation = int(path.stem)
        except ValueError as exc:
            raise StorageError(f"invalid manifest snapshot name: {path.name}") from exc
        result[generation] = path
    return result


def read_snapshot(path: Path, data_dir: Path) -> FileManifest:
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise StorageError(f"cannot read manifest snapshot {path.name}: {exc}") from exc
    return decode_manifest(payload, data_dir)


def write_atomic(target: Path, payload: bytes, retries: int, delay: float) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    temp.write_bytes(payload)
    for attempt in range(retries):
        try:
            temp.replace(target)
            return
        except OSError as exc:
            if attempt == retries - 1:
                _remove_temp(temp)
                raise StorageError(f"cannot replace {target.name}: {exc}") from exc
            sleep(delay)


def _remove_temp(temp: Path) -> None:
    try:
        temp.unlink()
    except FileNotFoundError:
        pass  # swallow: nothing was left behind
    except OSError as exc:
        log_event("temp_cleanup_failed", file=temp.name, error=str(exc))  # swallow: reported above
