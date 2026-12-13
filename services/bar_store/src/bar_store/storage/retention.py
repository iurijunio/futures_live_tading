from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from contracts.bar_files import FileManifest
from service_kit.logging import log_event

from bar_store.storage.manifest_io import manifest_temp_files, read_snapshot, snapshots


@dataclass(slots=True)
class DeferredDeleter:
    """Keeps a failed delete for the next commit or the next start."""

    data_dir: Path
    pending: set[Path] = field(default_factory=set)

    def delete(self, path: Path) -> None:
        if self._delete(path):
            self.pending.discard(path)
        else:
            self.pending.add(path)

    def retry(self) -> int:
        """Delete what can go now; return the number still deferred."""
        for path in sorted(self.pending):
            if self._delete(path):
                self.pending.discard(path)
        return len(self.pending)

    def _delete(self, path: Path) -> bool:
        try:
            path.unlink()
        except FileNotFoundError:
            return True
        except OSError as exc:
            log_event("delete_deferred", file=self._display(path), error=str(exc))
            return False
        return True

    def _display(self, path: Path) -> str:
        try:
            return path.relative_to(self.data_dir).as_posix()
        except ValueError:
            return path.name


def active_manifests(data_dir: Path, current: FileManifest | None, keep: int) -> tuple[FileManifest, ...]:
    """Return the current generation and the retained generations before it."""
    if current is None:
        return ()
    lowest = max(1, current.generation - keep + 1)
    result = [current]
    for generation, path in sorted(snapshots(data_dir).items()):
        if lowest <= generation < current.generation:
            result.append(read_snapshot(path, data_dir))
    return tuple(result)


def cleanup_unused_files(
    data_dir: Path, current: FileManifest | None, deleter: DeferredDeleter, keep: int
) -> None:
    """Roll back uncommitted files and retire files outside the retention window."""
    active = active_manifests(data_dir, current, keep)
    used_files = {path for manifest in active for files in manifest.tables.values() for path in files}
    for relative in _parquet_files(data_dir):
        if relative not in used_files:
            deleter.delete(data_dir / relative)
    active_generations = {manifest.generation for manifest in active}
    for generation, path in snapshots(data_dir).items():
        if generation not in active_generations:
            deleter.delete(path)
    for path in manifest_temp_files(data_dir):
        deleter.delete(path)
    _remove_empty_year_dirs(data_dir)


def _remove_empty_year_dirs(data_dir: Path) -> None:
    for path in sorted(data_dir.glob("symbol=*/year=*")):
        if path.is_symlink() or not path.is_dir() or any(path.iterdir()):
            continue
        try:
            path.rmdir()
        except OSError as exc:
            log_event(
                "directory_cleanup_failed",
                file=path.relative_to(data_dir).as_posix(),
                error=str(exc),
            )


def _parquet_files(data_dir: Path) -> tuple[str, ...]:
    if not data_dir.exists():
        return ()
    return tuple(
        path.relative_to(data_dir).as_posix() for path in data_dir.rglob("*.parquet") if path.is_file()
    )
