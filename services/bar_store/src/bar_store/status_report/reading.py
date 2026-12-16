from __future__ import annotations

from array import array
from collections.abc import Container, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from threading import Lock, Timer
from time import monotonic
from types import TracebackType
from urllib.parse import unquote

import duckdb
from contracts.bar_files import FileManifest, TableName
from domain.bar_quality import bar_datetime
from domain.bar_status import FetchCoverage, normalize_ranges
from domain.bars import NS_PER_MINUTE
from domain.calendar import MinuteRange

from bar_store.storage.errors import StorageError
from bar_store.storage.generation_writer import bar_group, small_group

type ContractPair = tuple[str, str]
type BarKey = tuple[str, str, date]
type Row = dict[str, object]
type BarRanges = tuple[MinuteRange, ...]
type DayRuns = tuple[BarRuns, ...]
type BarRuns = tuple[array[int], array[int], int]  # starts, ends (ns), bar count
type FileBars = dict[ContractPair, dict[date, BarRuns]]
BLOCK_ROWS = 8192
DUCKDB_THREADS = 2  # more query threads keep buffers that outlive the cache


@dataclass(frozen=True, slots=True)
class QueryData:
    bars: Mapping[BarKey, DayRuns]  # compact runs; ranges are built for the days a query reports
    counts: Mapping[BarKey, int]
    coverage: Mapping[ContractPair, FetchCoverage]
    final: Mapping[tuple[str, str, date], Row]
    gaps: Mapping[ContractPair, tuple[Row, ...]]


@dataclass(slots=True)
class TableRows:
    """One table file as columns; dictionaries are made only for rows a query needs."""

    names: tuple[str, ...]
    columns: dict[str, list[object]]

    def matching(self, pairs: Container[ContractPair]) -> Iterator[Row]:
        symbols, expiries = self.columns["symbol"], self.columns["expiry"]
        for index, (symbol, expiry) in enumerate(zip(symbols, expiries, strict=True)):
            if (str(symbol), str(expiry)) in pairs:
                yield {name: self.columns[name][index] for name in self.names}


class StatusCache:
    """Parsed files keyed by path and contract, released by a timer after the last query."""

    def __init__(self, idle_seconds: float) -> None:
        self._lock = Lock()
        self._connection = duckdb.connect(config={"threads": DUCKDB_THREADS})
        self._bars: dict[str, FileBars] = {}
        self._tables: dict[tuple[TableName, str], TableRows] = {}
        self._paths: frozenset[str] = frozenset()
        self._idle_seconds = idle_seconds
        self._last_use = monotonic()
        self._active = 0
        self._timer: Timer | None = None

    def retain(self, manifest: FileManifest) -> None:
        paths = frozenset(path for files in manifest.tables.values() for path in files)
        with self._lock:
            if paths == self._paths:
                return
            self._paths = paths
            self._bars = {path: data for path, data in self._bars.items() if path in paths}
            self._tables = {key: rows for key, rows in self._tables.items() if key[1] in paths}

    def file_bars(self, data_dir: Path, path: str) -> FileBars:
        with self._lock:
            cached = self._bars.get(path)
            if cached is None:
                cached = _read_bar_file(self._connection, data_dir / path)
                self._bars[path] = cached
            return cached  # entries are replaced, never changed after storage

    def table_file(self, table: TableName, data_dir: Path, path: str) -> TableRows:
        key = (table, path)
        with self._lock:
            cached = self._tables.get(key)
            if cached is None:
                cached = _read_table_file(self._connection, table, data_dir / path)
                self._tables[key] = cached
            return cached

    def begin(self) -> None:
        with self._lock:
            self._active += 1

    def end(self) -> None:
        with self._lock:
            self._active -= 1
            self._last_use = monotonic()
            if self._active == 0 and self._timer is None and self._idle_seconds > 0:
                self._start_timer(self._idle_seconds)

    def _start_timer(self, delay: float) -> None:
        timer = Timer(delay, self._expire)
        timer.daemon = True
        self._timer = timer
        timer.start()

    def _expire(self) -> None:
        with self._lock:
            self._timer = None
            if self._active:
                self._start_timer(self._idle_seconds)
                return
            remaining = self._idle_seconds - (monotonic() - self._last_use)
            if remaining > 0:
                self._start_timer(remaining)
                return
            self._clear_locked()

    def _clear_locked(self) -> None:
        self._bars.clear()
        self._tables.clear()
        self._paths = frozenset()
        self._connection.close()
        self._connection = duckdb.connect(config={"threads": DUCKDB_THREADS})


class ManifestReader:
    """Reads one manifest generation through the shared compact-file cache."""

    def __init__(self, data_dir: Path, manifest: FileManifest, cache: StatusCache) -> None:
        self.data_dir = data_dir
        self.manifest = manifest
        self.cache = cache

    def __enter__(self) -> ManifestReader:
        self.cache.begin()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.cache.end()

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
        paths = self._bar_paths({symbol}, None)
        pair = (symbol, expiry)
        latest: int | None = None
        for path in paths:
            for runs in self.cache.file_bars(self.data_dir, path).get(pair, {}).values():
                for end in runs[1]:
                    value = end - NS_PER_MINUTE
                    latest = value if latest is None else max(latest, value)
        return latest

    def _load_bars(
        self, pairs: tuple[ContractPair, ...], first: date, last: date
    ) -> tuple[dict[BarKey, DayRuns], dict[BarKey, int]]:
        bars: dict[BarKey, DayRuns] = {}
        counts: dict[BarKey, int] = {}
        pair_set = set(pairs)
        years = set(range(first.year, last.year + 1))
        for path in self._bar_paths({symbol for symbol, _ in pairs}, years):
            for pair, days in self.cache.file_bars(self.data_dir, path).items():
                if pair not in pair_set:
                    continue
                for day, runs in days.items():
                    if not first <= day <= last:
                        continue
                    key = (*pair, day)
                    bars[key] = (*bars.get(key, ()), runs)
                    counts[key] = counts.get(key, 0) + runs[2]
        return bars, counts

    def _coverage(self, pairs: tuple[ContractPair, ...]) -> dict[ContractPair, FetchCoverage]:
        pair_set = frozenset(pairs)
        ranges_by_contract: dict[ContractPair, list[MinuteRange]] = {}
        for path in self._table_paths(TableName.FETCH_RECORDS, pairs):
            for row in self.cache.table_file(TableName.FETCH_RECORDS, self.data_dir, path).matching(pair_set):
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
        pair_set = frozenset(pairs)
        rows: dict[tuple[str, str, date], Row] = {}
        for path in self._table_paths(TableName.FINAL_MARKS, pairs):
            for row in self.cache.table_file(TableName.FINAL_MARKS, self.data_dir, path).matching(pair_set):
                day = row["trade_date"]
                if first <= day <= last:
                    rows[(str(row["symbol"]), str(row["expiry"]), day)] = row
        return rows

    def _gaps(
        self, symbols: tuple[str, ...], pairs: tuple[ContractPair, ...]
    ) -> dict[ContractPair, tuple[Row, ...]]:
        if not symbols:
            return {}
        pair_set = frozenset(pairs)
        grouped: dict[ContractPair, list[Row]] = {}
        for path in self._table_paths(TableName.KNOWN_GAPS, pairs):
            for row in self.cache.table_file(TableName.KNOWN_GAPS, self.data_dir, path).matching(pair_set):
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


def bar_ranges(runs: BarRuns) -> BarRanges:
    return tuple(
        MinuteRange(bar_datetime(start), bar_datetime(end)) for start, end in zip(*runs[:2], strict=True)
    )


def _read_bar_file(connection: duckdb.DuckDBPyConnection, path: Path) -> FileBars:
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
    grouped: FileBars = {}
    for block in _blocks(connection, sql, [NS_PER_MINUTE, path.as_posix()]):
        for symbol, expiry, day, start, end, count in block:
            pair = (str(symbol), str(expiry))
            days = grouped.setdefault(pair, {})
            entry = days.setdefault(day, (array("q"), array("q"), 0))
            entry[0].append(int(start))
            entry[1].append(int(end) + NS_PER_MINUTE)
            days[day] = (entry[0], entry[1], entry[2] + int(count))
    return grouped


def _read_table_file(connection: duckdb.DuckDBPyConnection, table: TableName, path: Path) -> TableRows:
    if table is TableName.FETCH_RECORDS:
        names = (
            "symbol",
            "expiry",
            "requested_start",
            "requested_end",
            "connected_before",
            "connected_after",
            "complete",
        )
        timestamps = frozenset({"requested_start", "requested_end"})
    elif table is TableName.FINAL_MARKS:
        names = ("symbol", "expiry", "trade_date", "marked_at", "changed_at")
        timestamps = frozenset({"marked_at", "changed_at"})
    elif table is TableName.KNOWN_GAPS:
        names = ("symbol", "expiry", "start", "end", "recorded_at", "filled_at")
        timestamps = frozenset(names[2:])
    else:
        return TableRows((), {})
    selections = ", ".join(
        name if name not in timestamps else f'epoch_ns("{name}") AS "{name}"' for name in names
    )
    columns: dict[str, list[object]] = {name: [] for name in names}
    for block in _blocks(connection, f"SELECT {selections} FROM read_parquet(?)", [path.as_posix()]):
        for row in block:
            for name, value in zip(names, row, strict=True):
                columns[name].append(value)
    return TableRows(names, columns)


def _blocks(
    connection: duckdb.DuckDBPyConnection, sql: str, params: Sequence[object]
) -> Iterator[Sequence[tuple[object, ...]]]:
    try:
        cursor = connection.execute(sql, list(params))
        while block := cursor.fetchmany(BLOCK_ROWS):
            yield block
    except duckdb.Error as exc:
        raise StorageError(f"bar store query failed: {exc}") from exc
