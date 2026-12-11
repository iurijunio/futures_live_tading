from datetime import UTC, date, datetime

import duckdb
import pyarrow as pa
import pytest
from bar_store.config import StorageConfig
from bar_store.storage import BarStore
from bar_store.storage.errors import StorageError
from bar_store_sample_data import (
    empty_table,
    make_bars,
    read_bars,
    tables_with_bars,
)
from contracts.bar_files import BARS_SCHEMA, TableName

YEAR_FILES = 2


def test_commit_spans_two_year_files(config: StorageConfig) -> None:
    entries = [
        (date(2026, 12, 31), datetime(2026, 12, 31, 23, tzinfo=UTC), 100),
        (date(2027, 1, 1), datetime(2027, 1, 1, 0, tzinfo=UTC), 200),
    ]

    with BarStore(config) as store:
        manifest = store.commit(tables_with_bars(entries))

    paths = manifest.tables[TableName.BARS]
    assert len(paths) == YEAR_FILES
    assert any("year=2026" in path for path in paths)
    assert any("year=2027" in path for path in paths)
    connection = duckdb.connect()
    try:
        rows = read_bars(connection, [config.data_dir / path for path in paths])
    finally:
        connection.close()
    assert [row[2] for row in rows] == [date(2026, 12, 31), date(2027, 1, 1)]


def test_session_opening_on_new_year_eve_uses_the_trading_year(config: StorageConfig) -> None:
    entry = (date(2027, 1, 1), datetime(2026, 12, 31, 23, tzinfo=UTC), 100)

    with BarStore(config) as store:
        manifest = store.commit(tables_with_bars([entry]))

    paths = manifest.tables[TableName.BARS]
    assert len(paths) == 1
    assert "year=2027" in paths[0]
    connection = duckdb.connect()
    try:
        rows = read_bars(connection, [config.data_dir / path for path in paths])
    finally:
        connection.close()
    assert rows[0][2] == date(2027, 1, 1)


def test_partial_commit_copies_untouched_manifest_files(config: StorageConfig) -> None:
    entry = (date(2026, 4, 8), datetime(2026, 4, 8, 15, tzinfo=UTC), 100)
    with BarStore(config) as store:
        first = store.commit(tables_with_bars([entry]))
        second = store.commit({TableName.BARS: make_bars([entry])})

    assert second.generation == first.generation + 1
    assert second.tables[TableName.BARS] != first.tables[TableName.BARS]
    for table in (TableName.FETCH_RECORDS, TableName.CORRECTIONS, TableName.LOAD_LOG):
        assert second.tables[table] == first.tables[table]


def test_partial_commit_keeps_other_symbol_year_files(config: StorageConfig) -> None:
    first = tables_with_bars([(date(2026, 4, 8), datetime(2026, 4, 8, 15, tzinfo=UTC), 100)])
    second = pa.Table.from_pylist(
        [
            {
                "symbol": "OTHER",
                "expiry": "2027-03",
                "trade_date": date(2026, 4, 8),
                "ts": datetime(2026, 4, 8, 16, tzinfo=UTC),
                "open": 200,
                "high": 200,
                "low": 200,
                "close": 200,
                "volume": 10,
                "flags": [],
                "written_at": datetime(2026, 4, 8, 16, tzinfo=UTC),
            }
        ],
        schema=BARS_SCHEMA,
    )

    with BarStore(config) as store:
        initial = store.commit(first)
        updated = store.commit({TableName.BARS: second})

    assert len(updated.tables[TableName.BARS]) == len(initial.tables[TableName.BARS]) + 1
    assert any(path in updated.tables[TableName.BARS] for path in initial.tables[TableName.BARS])


def test_wrong_table_schema_is_rejected(config: StorageConfig) -> None:
    tables = tables_with_bars([])
    tables[TableName.BARS] = empty_table(TableName.FETCH_RECORDS)

    with BarStore(config) as store, pytest.raises(StorageError, match="does not match"):
        store.commit(tables)
