from __future__ import annotations

import multiprocessing
from pathlib import Path
from time import sleep

import pytest
from bar_store.config import StorageConfig
from bar_store.storage.errors import InstanceLockedError
from bar_store.storage.instance_lock import InstanceLock


def _hold_lock(data_dir: str, queue: object) -> None:
    lock = InstanceLock(Path(data_dir))
    lock.acquire(timeout=10)
    queue.put("locked")  # type: ignore[attr-defined]
    sleep(30)


def test_second_instance_is_refused(config: StorageConfig) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    with InstanceLock(config.data_dir) as first:
        second = InstanceLock(config.data_dir)
        with pytest.raises(InstanceLockedError, match="another bar_store instance"):
            second.acquire(timeout=0.0)
        assert first.is_locked


def test_killed_instance_does_not_block_a_new_start(config: StorageConfig) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    queue: object = multiprocessing.Queue()
    process = multiprocessing.Process(target=_hold_lock, args=(str(config.data_dir), queue))
    process.start()
    try:
        assert queue.get(timeout=10) == "locked"  # type: ignore[attr-defined]
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=10)
    assert process.exitcode is not None

    with InstanceLock(config.data_dir) as new_lock:
        assert new_lock.is_locked
