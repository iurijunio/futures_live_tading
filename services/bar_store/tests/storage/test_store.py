from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import BinaryIO

import duckdb
import pytest
from bar_store.config import StorageConfig
from bar_store.storage import BarStore
from bar_store.storage.errors import InstanceLockedError
from bar_store.storage.manifest_io import snapshots
from bar_store_sample_data import (
    current_bar_paths,
    open_bars,
    read_bars,
    tables_with_bars,
)
from contracts.bar_files import MANIFEST_FILE, current_files
from support import SimulatedCrashError

OLD_PRICE = 100
NEW_PRICE = 200
THIRD_PRICE = 300


def _crash() -> None:
    raise SimulatedCrashError("stopped before the manifest switch")


def _commit_price(store: BarStore, price: int) -> None:
    store.commit(tables_with_bars([(date(2026, 6, 1), datetime(2026, 6, 1, tzinfo=UTC), price)]))


def _guard_unlink_while_held(
    monkeypatch: pytest.MonkeyPatch, held: list[Path], handles: list[BinaryIO | None]
) -> None:
    original = Path.unlink

    def guarded_unlink(path: Path) -> None:
        if held and path == held[0] and handles[0] is not None:
            raise PermissionError("reader holds the file")
        original(path)

    monkeypatch.setattr(Path, "unlink", guarded_unlink)


def test_crash_before_switch_rolls_back_uncommitted_files(config: StorageConfig) -> None:
    with (
        pytest.raises(SimulatedCrashError, match="manifest switch"),
        BarStore(config, crash_hook=_crash) as store,
    ):
        _commit_price(store, OLD_PRICE)

    assert list(config.data_dir.rglob("bars-*.parquet"))
    manifest = current_files(config.data_dir)
    assert manifest is not None
    assert manifest.generation == 1

    with BarStore(config) as restarted:
        assert restarted.current().generation == 1
    assert not list(config.data_dir.rglob("bars-*.parquet"))
    assert set(snapshots(config.data_dir)) == {1}


def test_second_instance_is_refused(config: StorageConfig) -> None:
    fast = replace(config, lock_timeout=0.0)
    with BarStore(fast) as first:
        with pytest.raises(InstanceLockedError, match="another bar_store instance"), BarStore(fast):
            pass
        assert first.current().generation == 1


def test_reader_sees_old_data_and_delete_is_deferred(
    config: StorageConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    small = replace(config, keep_generations=1)
    held: list[Path] = []
    handles: list[BinaryIO | None] = [None]
    _guard_unlink_while_held(monkeypatch, held, handles)
    with BarStore(small) as store:
        _commit_price(store, OLD_PRICE)
    old_path = current_bar_paths(small.data_dir)[0]
    held.append(old_path)

    connection = duckdb.connect()
    try:
        old_result = open_bars(connection, (old_path,))
        handle = old_path.open("rb")
        handles[0] = handle
        try:
            with BarStore(small) as store:
                _commit_price(store, NEW_PRICE)
            assert old_result.fetchall()[0][3] == OLD_PRICE
            assert read_bars(connection, current_bar_paths(small.data_dir))[0][3] == NEW_PRICE
            assert old_path.exists()
        finally:
            handle.close()
            handles[0] = None

        with BarStore(small) as store:
            _commit_price(store, THIRD_PRICE)
        assert not old_path.exists()
        assert read_bars(connection, current_bar_paths(small.data_dir))[0][3] == THIRD_PRICE
    finally:
        connection.close()


def test_deferred_delete_is_retried_at_start(config: StorageConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    small = replace(config, keep_generations=1)
    original = Path.unlink
    old: list[Path] = []
    failed = False

    def guarded_unlink(path: Path) -> None:
        nonlocal failed
        if old and path == old[0] and not failed:
            failed = True
            raise PermissionError("reader holds the file")
        original(path)

    monkeypatch.setattr(Path, "unlink", guarded_unlink)
    with BarStore(small) as store:
        _commit_price(store, OLD_PRICE)
    old.append(current_bar_paths(small.data_dir)[0])
    with BarStore(small) as store:
        _commit_price(store, NEW_PRICE)
    assert old[0].exists()

    with BarStore(small):
        pass
    assert not old[0].exists()


def test_start_cleans_temp_files_and_empty_year_dirs(config: StorageConfig) -> None:
    with BarStore(config):
        pass
    temp = config.data_dir / f"{MANIFEST_FILE}.999.tmp"
    temp.write_text("half written", encoding="utf-8")
    empty_year = config.data_dir / "symbol=TEST" / "year=2030"
    empty_year.mkdir(parents=True)
    outside = config.data_dir.parent / "outside.parquet"
    outside.write_text("not ours", encoding="utf-8")

    with BarStore(config):
        pass

    assert not temp.exists()
    assert not empty_year.exists()
    assert outside.exists()
