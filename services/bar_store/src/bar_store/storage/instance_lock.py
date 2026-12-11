from __future__ import annotations

from pathlib import Path

from filelock import FileLock, Timeout

from bar_store.config import DEFAULT_LOCK_TIMEOUT
from bar_store.storage.errors import InstanceLockedError

LOCK_FILE = "bar_store.lock"


class InstanceLock:
    """Cross-platform single-writer lock left behind harmlessly by a killed process."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / LOCK_FILE
        self._file_lock = FileLock(self.path)

    @property
    def is_locked(self) -> bool:
        return self._file_lock.is_locked

    def acquire(self, timeout: float = DEFAULT_LOCK_TIMEOUT) -> None:
        try:
            self._file_lock.acquire(timeout=timeout)
        except Timeout as exc:
            raise InstanceLockedError(f"another bar_store instance holds {LOCK_FILE}") from exc

    def release(self) -> None:
        if self._file_lock.is_locked:
            self._file_lock.release()

    def __enter__(self) -> InstanceLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
