from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
from contracts.bar_files import (
    BARS_SCHEMA,
    TABLE_NAMES,
    TABLE_SCHEMAS,
    TableName,
    current_files,
)

SYMBOL = "TEST"
EXPIRY = "2027-03"
BarEntry = tuple[date, datetime, int]
BAR_QUERY = (
    'SELECT symbol, expiry, trade_date, "open" FROM read_parquet(?, '
    "hive_partitioning=true, union_by_name=true) ORDER BY ts"
)


def empty_table(table: TableName) -> pa.Table:
    arrays = [pa.array([], type=field.type) for field in TABLE_SCHEMAS[table]]
    return pa.Table.from_arrays(arrays, schema=TABLE_SCHEMAS[table])


def empty_tables() -> dict[TableName, pa.Table]:
    return {table: empty_table(table) for table in TABLE_NAMES}


def make_bars(entries: Iterable[BarEntry]) -> pa.Table:
    rows = [
        {
            "symbol": SYMBOL,
            "expiry": EXPIRY,
            "trade_date": trade_date,
            "ts": ts,
            "open": price,
            "high": price + 1,
            "low": price - 1,
            "close": price,
            "volume": 10,
            "flags": [],
            "written_at": ts,
        }
        for trade_date, ts, price in entries
    ]
    return pa.Table.from_pylist(rows, schema=BARS_SCHEMA)


def tables_with_bars(entries: Iterable[BarEntry]) -> dict[TableName, pa.Table]:
    tables = empty_tables()
    tables[TableName.BARS] = make_bars(entries)
    return tables


def current_bar_paths(data_dir: Path) -> tuple[Path, ...]:
    manifest = current_files(data_dir)
    if manifest is None:
        return ()
    return tuple(data_dir / path for path in manifest.tables[TableName.BARS])


def open_bars(connection: duckdb.DuckDBPyConnection, paths: Iterable[Path]) -> duckdb.DuckDBPyConnection:
    return connection.execute(BAR_QUERY, [[path.as_posix() for path in paths]])


def read_bars(connection: duckdb.DuckDBPyConnection, paths: Iterable[Path]) -> list[tuple]:
    return open_bars(connection, paths).fetchall()
