from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote

import pyarrow as pa
from contracts.bar_files import TABLE_NAMES, TABLE_SCHEMAS, TableName, write_parquet

from bar_store.storage.errors import StorageError

GROUP_PATTERN = re.compile(r"symbol=([^/]+)/year=(\d{4})")
SMALL_PATH_PARTS = 4
SmallGroup = tuple[str, str]  # symbol, expiry
GroupedTables = Mapping[SmallGroup, pa.Table]


@dataclass(frozen=True)
class GroupedTable:
    """Full rows for each touched contract group of a small table."""

    groups: GroupedTables


@dataclass(frozen=True)
class GroupedBars:
    """Full rows for each touched (symbol, year) bar group."""

    groups: Mapping[tuple[str, int], pa.Table]


@dataclass(frozen=True)
class WrittenTable:
    paths: tuple[str, ...]
    groups: frozenset[SmallGroup] | None = None


def bar_group(path: str) -> tuple[str, str] | None:
    match = GROUP_PATTERN.search(path)
    return match.groups() if match else None


def small_group(path: str, table: TableName) -> SmallGroup | None:
    """Contract group encoded in a grouped small-table path, or None for a legacy flat path."""
    parts = PurePosixPath(path).parts
    if len(parts) != SMALL_PATH_PARTS or parts[0] != table.value or not parts[-1].endswith(".parquet"):
        return None
    return unquote(parts[1]), parts[2]


def write_generation(
    data_dir: Path,
    generation: int,
    tables: Mapping[TableName, pa.Table | GroupedTable | GroupedBars],
) -> dict[TableName, WrittenTable]:
    """Write a complete set of new files for one manifest generation."""
    _check_tables(tables)
    result: dict[TableName, WrittenTable] = {}
    for table in TABLE_NAMES:
        values = tables.get(table)
        if values is None:
            continue
        if table is TableName.BARS:
            if isinstance(values, GroupedBars):
                result[table] = WrittenTable(_write_bar_groups(data_dir, generation, values))
            else:
                assert isinstance(values, pa.Table)
                result[table] = WrittenTable(_write_bars(data_dir, generation, values))
        elif isinstance(values, GroupedTable):
            result[table] = _write_grouped_small(data_dir, generation, table, values)
        else:
            result[table] = WrittenTable((_write_table(data_dir, generation, table, values),))
    return result


def _check_tables(tables: Mapping[TableName, pa.Table | GroupedTable | GroupedBars]) -> None:
    extra = [str(table) for table in tables if table not in TABLE_NAMES]
    if extra:
        raise StorageError(f"generation tables mismatch: extra={extra}")
    for table, values in tables.items():
        schema = TABLE_SCHEMAS[table]
        if isinstance(values, (GroupedTable, GroupedBars)):
            for group_table in values.groups.values():
                if not group_table.schema.equals(schema, check_metadata=False):
                    raise StorageError(f"{table.value} table does not match its file schema")
        elif not values.schema.equals(schema, check_metadata=False):
            raise StorageError(f"{table.value} table does not match its file schema")


def _write_bar_groups(data_dir: Path, generation: int, grouped: GroupedBars) -> tuple[str, ...]:
    paths: list[str] = []
    for (symbol, year), values in sorted(grouped.groups.items()):
        relative = f"symbol={_symbol_component(symbol)}/year={year:04d}/bars-{generation:012d}.parquet"
        _write_file(data_dir, relative, values.combine_chunks())
        paths.append(relative)
    return tuple(paths)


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


def _write_grouped_small(
    data_dir: Path,
    generation: int,
    table: TableName,
    grouped: GroupedTable,
) -> WrittenTable:
    paths: list[str] = []
    for (symbol, expiry), values in sorted(grouped.groups.items()):
        if values.num_rows == 0:
            continue
        relative = small_table_path(table, generation, (symbol, expiry))
        _write_file(data_dir, relative, values)
        paths.append(relative)
    return WrittenTable(tuple(paths), frozenset(grouped.groups))


def small_table_path(table: TableName, generation: int, group: SmallGroup) -> str:
    symbol, expiry = group
    return f"{table.value}/{_symbol_component(symbol)}/{expiry}/{table.value}-{generation:012d}.parquet"


def _symbol_component(symbol: str) -> str:
    component = quote(symbol, safe="")
    if component in ("", ".", ".."):
        raise StorageError(f"invalid symbol for a file path: {symbol!r}")
    return component


def _write_table(data_dir: Path, generation: int, table: TableName, values: pa.Table) -> str:
    relative = f"{table.value}/{table.value}-{generation:012d}.parquet"
    _write_file(data_dir, relative, values)
    return relative


def _write_file(data_dir: Path, relative: str, values: pa.Table) -> None:
    target = data_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    write_parquet(values, target)
