from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import TracebackType
from urllib.parse import unquote

import duckdb
from contracts.bar_files import FileManifest, TableName
from domain.bar_quality import bar_datetime
from domain.bar_status import MINUTE, normalize_ranges
from domain.calendar import MinuteRange

from bar_store.storage.errors import StorageError
from bar_store.storage.generation_writer import bar_group

type ContractPair = tuple[str, str]
type BarKey = tuple[str, str, date]
type Row = dict[str, object]


@dataclass(frozen=True, slots=True)
class QueryData:
    bars: Mapping[BarKey, tuple[MinuteRange, ...]]
    counts: Mapping[BarKey, int]
    fetch: tuple[Row, ...]
    final: tuple[Row, ...]
    gaps: tuple[Row, ...]


class ManifestReader:
    """Reads one manifest generation with DuckDB, only the files a query needs."""

    def __init__(self, data_dir: Path, manifest: FileManifest) -> None:
        self.data_dir = data_dir
        self.manifest = manifest
        self.connection = duckdb.connect()

    def __enter__(self) -> ManifestReader:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.connection.close()

    def load(
        self,
        contracts: Iterable[ContractPair],
        symbols: Iterable[str],
        first: date,
        last: date,
    ) -> QueryData:
        pairs = tuple(sorted(set(contracts)))
        group = tuple(sorted(set(symbols)))
        years = set(range(first.year, last.year + 1))
        paths = self._bar_paths({symbol for symbol, _ in pairs}, years)
        bar_rows = self._bars(paths, pairs, first, last)
        return QueryData(
            bars=_bar_ranges(bar_rows),
            counts=_bar_counts(bar_rows),
            fetch=self._fetch(group),
            final=self._final(group, first, last),
            gaps=self._gaps(group),
        )

    def last_ts(self, symbol: str, expiry: str) -> int | None:
        paths = self._bar_paths({symbol}, None)
        if not paths:
            return None
        sql = (
            "SELECT MAX(epoch_ns(ts)) FROM read_parquet(?, hive_partitioning=true, union_by_name=true) "
            "WHERE symbol = ? AND expiry = ?"
        )
        rows = self._query(sql, [paths, symbol, expiry])
        value = rows[0][0] if rows else None
        return int(value) if value is not None else None

    def _bars(
        self,
        paths: list[str],
        pairs: tuple[ContractPair, ...],
        first: date,
        last: date,
    ) -> tuple[tuple[str, str, date, int], ...]:
        if not paths or not pairs:
            return ()
        placeholders = ", ".join("(?, ?)" for _ in pairs)
        sql = (
            "SELECT symbol, expiry, trade_date, epoch_ns(ts) "
            "FROM read_parquet(?, hive_partitioning=true, union_by_name=true) "
            f"WHERE (symbol, expiry) IN ({placeholders}) AND trade_date BETWEEN ? AND ?"
        )
        params: list[object] = [paths]
        params.extend(value for pair in pairs for value in pair)
        params.extend((first, last))
        return tuple(self._query(sql, params))  # type: ignore[return-value]

    def _fetch(self, symbols: tuple[str, ...]) -> tuple[Row, ...]:
        if not symbols:
            return ()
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
        paths = self._table_paths(TableName.FETCH_RECORDS)
        if not paths:
            return ()
        timestamps = frozenset({"requested_start", "requested_end", "fetched_at"})
        selections = ", ".join(
            name if name not in timestamps else f'epoch_ns("{name}") AS "{name}"' for name in names
        )
        sql = (
            f"SELECT {selections} FROM read_parquet(?, union_by_name=true) "
            f"WHERE symbol IN ({_placeholders(symbols)})"
        )
        return self._records(names, self._query(sql, [paths, *symbols]))

    def _final(self, symbols: tuple[str, ...], first: date, last: date) -> tuple[Row, ...]:
        if not symbols:
            return ()
        names = (
            "symbol",
            "expiry",
            "trade_date",
            "fetched_at",
            "marked_at",
            "changed_at",
        )
        timestamps = frozenset({"fetched_at", "marked_at", "changed_at"})
        selections = ", ".join(
            name if name not in timestamps else f"epoch_ns({name}) AS {name}" for name in names
        )
        paths = self._table_paths(TableName.FINAL_MARKS)
        if not paths:
            return ()
        sql = (
            f"SELECT {selections} FROM read_parquet(?, union_by_name=true) "
            f"WHERE symbol IN ({_placeholders(symbols)}) AND trade_date BETWEEN ? AND ?"
        )
        params: list[object] = [paths, *symbols, first, last]
        return self._records(names, self._query(sql, params))

    def _gaps(self, symbols: tuple[str, ...]) -> tuple[Row, ...]:
        if not symbols:
            return ()
        names = ("symbol", "expiry", "start", "end", "recorded_at", "filled_at")
        selections = ", ".join(f'epoch_ns("{name}") AS "{name}"' for name in names[2:])
        paths = self._table_paths(TableName.KNOWN_GAPS)
        if not paths:
            return ()
        sql = (
            f"SELECT symbol, expiry, {selections} FROM read_parquet(?, union_by_name=true) "
            f"WHERE symbol IN ({_placeholders(symbols)})"
        )
        return self._records(names, self._query(sql, [paths, *symbols]))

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

    def _table_paths(self, table: TableName) -> list[str]:
        return self._files(self.manifest.tables[table])

    def _files(self, paths: Sequence[str]) -> list[str]:
        files: list[str] = []
        for path in paths:
            target = self.data_dir / path
            if not target.is_file():
                raise FileNotFoundError(f"manifest lists a missing file: {path}")
            files.append(target.as_posix())
        return files

    def _query(self, sql: str, params: Sequence[object]) -> list[tuple[object, ...]]:
        try:
            return self.connection.execute(sql, list(params)).fetchall()
        except duckdb.Error as exc:
            raise StorageError(f"bar store query failed: {exc}") from exc

    def _records(self, names: Sequence[str], values: Sequence[tuple[object, ...]]) -> tuple[Row, ...]:
        return tuple(dict(zip(names, row, strict=True)) for row in values)


def _placeholders(values: Sequence[object]) -> str:
    return ", ".join("?" for _ in values)


def _bar_ranges(rows: Iterable[tuple[str, str, date, int]]) -> Mapping[BarKey, tuple[MinuteRange, ...]]:
    minutes: dict[BarKey, list[MinuteRange]] = defaultdict(list)
    for symbol, expiry, day, value in rows:
        moment = bar_datetime(int(value))
        minutes[(symbol, expiry, day)].append(MinuteRange(moment, moment + MINUTE))
    return {key: normalize_ranges(values) for key, values in minutes.items()}


def _bar_counts(rows: Iterable[tuple[str, str, date, int]]) -> Mapping[BarKey, int]:
    counts: dict[BarKey, int] = defaultdict(int)
    for symbol, expiry, day, _value in rows:
        counts[(symbol, expiry, day)] += 1
    return dict(counts)
