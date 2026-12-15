from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from threading import Lock
from types import TracebackType
from urllib.parse import unquote

import duckdb
from contracts.bar_files import FileManifest, TableName
from domain.bar_quality import bar_datetime
from domain.bar_status import FetchCoverage, normalize_ranges
from domain.bars import NS_PER_MINUTE, to_ns
from domain.calendar import MinuteRange

from bar_store.storage.errors import StorageError
from bar_store.storage.generation_writer import bar_group, small_group

type ContractPair = tuple[str, str]
type BarKey = tuple[str, str, date]
type Row = dict[str, object]
type BarRanges = tuple[MinuteRange, ...]
type BarFileData = dict[BarKey, tuple[BarRanges, int]]


@dataclass(frozen=True, slots=True)
class QueryData:
    bars: Mapping[BarKey, tuple[MinuteRange, ...]]
    counts: Mapping[BarKey, int]
    coverage: Mapping[ContractPair, FetchCoverage]
    final: Mapping[tuple[str, str, date], Row]
    gaps: Mapping[ContractPair, tuple[Row, ...]]


class StatusCache:
    """Parsed manifest files kept across status queries; files are immutable per generation path."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._connection = duckdb.connect()
        self._bars: dict[str, BarFileData] = {}
        self._tables: dict[tuple[TableName, str], tuple[Row, ...]] = {}
        self._paths: frozenset[str] = frozenset()

    def retain(self, manifest: FileManifest) -> None:
        paths = frozenset(path for files in manifest.tables.values() for path in files)
        with self._lock:
            if paths == self._paths:
                return
            self._paths = paths
            self._bars = {path: data for path, data in self._bars.items() if path in paths}
            self._tables = {key: rows for key, rows in self._tables.items() if key[1] in paths}

    def bar_file(self, data_dir: Path, path: str) -> BarFileData:
        with self._lock:
            cached = self._bars.get(path)
            if cached is None:
                cached = _read_bar_file(self._connection, data_dir / path)
                self._bars[path] = cached
            return cached

    def table_file(self, table: TableName, data_dir: Path, path: str) -> tuple[Row, ...]:
        key = (table, path)
        with self._lock:
            cached = self._tables.get(key)
            if cached is None:
                cached = _read_table_file(self._connection, table, data_dir / path)
                self._tables[key] = cached
            return cached


class ManifestReader:
    """Reads one manifest generation through the shared parsed-file cache."""

    def __init__(self, data_dir: Path, manifest: FileManifest, cache: StatusCache) -> None:
        self.data_dir = data_dir
        self.manifest = manifest
        self.cache = cache

    def __enter__(self) -> ManifestReader:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        return None

    def load(
        self,
        contracts: Iterable[ContractPair],
        symbols: Iterable[str],
        first: date,
        last: date,
    ) -> QueryData:
        pairs = tuple(sorted(set(contracts)))
        group = tuple(sorted(set(symbols)))
        self.cache.retain(self.manifest)
        bars, counts = self._load_bars(pairs, first, last)
        return QueryData(
            bars=bars,
            counts=counts,
            coverage=self._coverage(pairs),
            final=self._final(group, pairs, first, last),
            gaps=self._gaps(group, pairs),
        )

    def last_ts(self, symbol: str, expiry: str) -> int | None:
        self.cache.retain(self.manifest)
        latest: int | None = None
        for path in self._bar_paths({symbol}, None):
            for (item_symbol, item_expiry, _day), (ranges, _count) in self.cache.bar_file(
                self.data_dir, path
            ).items():
                if item_symbol != symbol or item_expiry != expiry or not ranges:
                    continue
                value = to_ns(ranges[-1].end) - NS_PER_MINUTE
                latest = value if latest is None else max(latest, value)
        return latest

    def _load_bars(
        self, pairs: tuple[ContractPair, ...], first: date, last: date
    ) -> tuple[dict[BarKey, BarRanges], dict[BarKey, int]]:
        if not pairs:
            return {}, {}
        pair_set = set(pairs)
        years = set(range(first.year, last.year + 1))
        bars: dict[BarKey, BarRanges] = {}
        counts: dict[BarKey, int] = {}
        for path in self._bar_paths({symbol for symbol, _ in pairs}, years):
            for key, (ranges, count) in self.cache.bar_file(self.data_dir, path).items():
                symbol, expiry, day = key
                if (symbol, expiry) not in pair_set or not first <= day <= last:
                    continue
                if key in bars:
                    bars[key] = normalize_ranges((*bars[key], *ranges))
                    counts[key] += count
                else:
                    bars[key] = ranges
                    counts[key] = count
        return bars, counts

    def _coverage(self, pairs: tuple[ContractPair, ...]) -> dict[ContractPair, FetchCoverage]:
        ranges_by_contract: dict[ContractPair, list[MinuteRange]] = {}
        for path in self._table_paths(TableName.FETCH_RECORDS, pairs):
            for row in self.cache.table_file(TableName.FETCH_RECORDS, self.data_dir, path):
                if not row["complete"] or not row["connected_before"] or not row["connected_after"]:
                    continue
                pair = (str(row["symbol"]), str(row["expiry"]))
                ranges_by_contract.setdefault(pair, []).append(
                    MinuteRange(
                        bar_datetime(int(row["requested_start"])),
                        bar_datetime(int(row["requested_end"])),
                    )
                )
        return {pair: FetchCoverage(normalize_ranges(ranges)) for pair, ranges in ranges_by_contract.items()}

    def _final(
        self,
        symbols: tuple[str, ...],
        pairs: tuple[ContractPair, ...],
        first: date,
        last: date,
    ) -> dict[tuple[str, str, date], Row]:
        if not symbols:
            return {}
        symbol_set = set(symbols)
        rows: dict[tuple[str, str, date], Row] = {}
        for path in self._table_paths(TableName.FINAL_MARKS, pairs):
            for row in self.cache.table_file(TableName.FINAL_MARKS, self.data_dir, path):
                day = row["trade_date"]
                if row["symbol"] in symbol_set and first <= day <= last:
                    rows[(str(row["symbol"]), str(row["expiry"]), day)] = row
        return rows

    def _gaps(
        self, symbols: tuple[str, ...], pairs: tuple[ContractPair, ...]
    ) -> dict[ContractPair, tuple[Row, ...]]:
        if not symbols:
            return {}
        symbol_set = set(symbols)
        grouped: dict[ContractPair, list[Row]] = {}
        for path in self._table_paths(TableName.KNOWN_GAPS, pairs):
            for row in self.cache.table_file(TableName.KNOWN_GAPS, self.data_dir, path):
                if row["symbol"] in symbol_set:
                    pair = (str(row["symbol"]), str(row["expiry"]))
                    grouped.setdefault(pair, []).append(row)
        return {pair: tuple(rows) for pair, rows in grouped.items()}

    def _bar_paths(self, symbols: set[str], years: set[int] | None) -> list[str]:
        selected: list[str] = []
        for path in self.manifest.tables[TableName.BARS]:
            group = bar_group(path)
            if group is None:
                raise StorageError(f"invalid bar path in manifest: {path}")
            symbol, year = unquote(group[0]), int(group[1])
            if symbol in symbols and (years is None or year in years):
                selected.append(path)
        return self._files(selected)

    def _table_paths(self, table: TableName, pairs: tuple[ContractPair, ...]) -> list[str]:
        pair_set = set(pairs)
        selected: list[str] = []
        for path in self.manifest.tables[table]:
            group = small_group(path, table)
            if group is None or group in pair_set:
                selected.append(path)
        return self._files(selected)

    def _files(self, paths: Sequence[str]) -> list[str]:
        files: list[str] = []
        for path in paths:
            target = self.data_dir / path
            if not target.is_file():
                raise FileNotFoundError(f"manifest lists a missing file: {path}")
            files.append(path)
        return files


def _read_bar_file(connection: duckdb.DuckDBPyConnection, path: Path) -> BarFileData:
    sql = """
        WITH ordered AS (
            SELECT symbol, expiry, trade_date, epoch_ns(ts) AS ns,
                epoch_ns(ts) - ? * (
                    row_number() OVER (
                        PARTITION BY symbol, expiry, trade_date ORDER BY ts
                    ) - 1
                ) AS grp
            FROM read_parquet(?)
        )
        SELECT symbol, expiry, trade_date, min(ns), max(ns), count(*)
        FROM ordered
        GROUP BY symbol, expiry, trade_date, grp
        ORDER BY symbol, expiry, trade_date, min(ns)
    """
    rows = _query(connection, sql, [NS_PER_MINUTE, path.as_posix()])
    grouped: dict[BarKey, tuple[list[MinuteRange], int]] = {}
    for symbol, expiry, day, start, end, count in rows:
        key = (str(symbol), str(expiry), day)
        minute_range = MinuteRange(bar_datetime(int(start)), bar_datetime(int(end) + NS_PER_MINUTE))
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = ([minute_range], int(count))
        else:
            entry[0].append(minute_range)
            grouped[key] = (entry[0], entry[1] + int(count))
    return {key: (tuple(ranges), count) for key, (ranges, count) in grouped.items()}


def _read_table_file(connection: duckdb.DuckDBPyConnection, table: TableName, path: Path) -> tuple[Row, ...]:
    if table is TableName.FETCH_RECORDS:
        names = (
            "symbol",
            "expiry",
            "caller",
            "requested_start",
            "requested_end",
            "connection",
            "connected_before",
            "connected_after",
            "complete",
            "fetched_at",
        )
        timestamps = frozenset({"requested_start", "requested_end", "fetched_at"})
        selections = ", ".join(
            name if name not in timestamps else f'epoch_ns("{name}") AS "{name}"' for name in names
        )
        sql = f"SELECT {selections} FROM read_parquet(?)"
    elif table is TableName.FINAL_MARKS:
        names = ("symbol", "expiry", "trade_date", "fetched_at", "marked_at", "changed_at")
        timestamps = frozenset({"fetched_at", "marked_at", "changed_at"})
        selections = ", ".join(
            name if name not in timestamps else f"epoch_ns({name}) AS {name}" for name in names
        )
        sql = f"SELECT {selections} FROM read_parquet(?)"
    elif table is TableName.KNOWN_GAPS:
        names = ("symbol", "expiry", "start", "end", "recorded_at", "filled_at")
        selections = ", ".join(f'epoch_ns("{name}") AS "{name}"' for name in names[2:])
        sql = f"SELECT symbol, expiry, {selections} FROM read_parquet(?)"
    else:
        return ()
    return _records(names, _query(connection, sql, [path.as_posix()]))


def _query(
    connection: duckdb.DuckDBPyConnection, sql: str, params: Sequence[object]
) -> list[tuple[object, ...]]:
    try:
        return connection.execute(sql, list(params)).fetchall()
    except duckdb.Error as exc:
        raise StorageError(f"bar store query failed: {exc}") from exc


def _records(names: Sequence[str], values: Sequence[tuple[object, ...]]) -> tuple[Row, ...]:
    return tuple(dict(zip(names, row, strict=True)) for row in values)
