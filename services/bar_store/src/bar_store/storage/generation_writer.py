from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa
from contracts.bar_files import TABLE_NAMES, TABLE_SCHEMAS, TableName, write_parquet

from bar_store.storage.errors import StorageError

GROUP_PATTERN = re.compile(r"symbol=([^/]+)/year=(\d{4})")


def bar_group(path: str) -> tuple[str, str] | None:
    match = GROUP_PATTERN.search(path)
    return match.groups() if match else None


def write_generation(
    data_dir: Path, generation: int, tables: Mapping[TableName, pa.Table]
) -> dict[TableName, tuple[str, ...]]:
    """Write a complete set of new files for one manifest generation."""
    _check_tables(tables)
    result: dict[TableName, tuple[str, ...]] = {}
    for table in TABLE_NAMES:
        values = tables.get(table)
        if values is None:
            continue
        if table is TableName.BARS:
            result[table] = _write_bars(data_dir, generation, values)
        else:
            result[table] = (_write_table(data_dir, generation, table, values),)
    return result


def _check_tables(tables: Mapping[TableName, pa.Table]) -> None:
    extra = [str(table) for table in tables if table not in TABLE_NAMES]
    if extra:
        raise StorageError(f"generation tables mismatch: extra={extra}")
    for table, values in tables.items():
        if not values.schema.equals(TABLE_SCHEMAS[table], check_metadata=False):
            raise StorageError(f"{table.value} table does not match its file schema")


def _write_bars(data_dir: Path, generation: int, table: pa.Table) -> tuple[str, ...]:
    groups: dict[tuple[str, int], list[int]] = {}
    symbols = table.column("symbol").to_pylist()
    days = table.column("trade_date").to_pylist()
    for index, (symbol, day) in enumerate(zip(symbols, days, strict=True)):
        if not isinstance(day, date):
            raise StorageError("bars trade_date must be a date")
        groups.setdefault((str(symbol), day.year), []).append(index)
    if not groups:
        return ()
    paths: list[str] = []
    for symbol, year in sorted(groups):
        relative = f"symbol={_symbol_component(symbol)}/year={year:04d}/bars-{generation:012d}.parquet"
        _write_file(data_dir, relative, table.take(groups[(symbol, year)]))
        paths.append(relative)
    return tuple(paths)


def _symbol_component(symbol: str) -> str:
    component = quote(symbol, safe="")
    if component in ("", ".", ".."):
        raise StorageError(f"invalid symbol for a file path: {symbol!r}")
    return component


def write_replacement(
    data_dir: Path,
    generation: int,
    old_path: str,
    values: pa.Table,
    index: int,
) -> str:
    """Write one corrected file under a new generation-specific name."""
    group = bar_group(old_path)
    if group is None:
        raise StorageError(f"invalid bar file path: {old_path}")
    symbol, year = group
    relative = f"symbol={symbol}/year={year}/bars-{generation:012d}-{index:06d}.parquet"
    _write_file(data_dir, relative, values)
    return relative


def _write_table(data_dir: Path, generation: int, table: TableName, values: pa.Table) -> str:
    relative = f"{table.value}/{table.value}-{generation:012d}.parquet"
    _write_file(data_dir, relative, values)
    return relative


def _write_file(data_dir: Path, relative: str, values: pa.Table) -> None:
    target = data_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    write_parquet(values, target)
