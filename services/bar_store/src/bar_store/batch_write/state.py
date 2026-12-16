from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.parquet as pq
from contracts.bar_files import (
    TABLE_NAMES,
    TABLE_SCHEMAS,
    FileManifest,
    TableName,
)
from domain.bar_quality import QualityBar
from domain.bars import to_ns

from bar_store.batch_write.context import batch_minutes
from bar_store.batch_write.models import BarValues, ContractContext
from bar_store.storage import BarStore
from bar_store.storage.generation_writer import GroupedBars, GroupedTable, bar_group, small_group

NS_FIELDS: dict[TableName, tuple[str, ...]] = {
    TableName.BARS: ("ts", "written_at"),
    TableName.FETCH_RECORDS: ("requested_start", "requested_end", "fetched_at"),
    TableName.CORRECTIONS: ("ts", "changed_at"),
    TableName.LOAD_LOG: ("requested_start", "requested_end", "first_ts", "last_ts", "written_at"),
    TableName.FINAL_MARKS: ("fetched_at", "marked_at", "changed_at"),
    TableName.KNOWN_GAPS: ("start", "end", "recorded_at", "filled_at"),
}
BarKey = tuple[str, int]
ContractKey = tuple[str, str]
Row = dict[str, object]
NO_PARTITIONING = ds.HivePartitioning(pa.schema([]))
BAR_FIELDS = tuple(field.name for field in TABLE_SCHEMAS[TableName.BARS])


@dataclass(slots=True)
class BarBuffer:
    """Pending bars as Arrow columns, never one dictionary per bar."""

    columns: dict[str, list[object]] = field(default_factory=lambda: {name: [] for name in BAR_FIELDS})

    def append(self, values: Sequence[object]) -> None:
        for name, value in zip(BAR_FIELDS, values, strict=True):
            self.columns[name].append(value)

    def copy(self) -> BarBuffer:
        return BarBuffer({name: list(values) for name, values in self.columns.items()})

    def contracts(self) -> set[ContractKey]:
        return set(zip(self.columns["symbol"], self.columns["expiry"], strict=True))

    def table(self) -> pa.Table:
        schema = TABLE_SCHEMAS[TableName.BARS]
        arrays = [pa.array(self.columns[field.name], type=field.type) for field in schema]
        return pa.Table.from_arrays(arrays, schema=schema)


@dataclass(slots=True)
class StateUpdates:
    bars: dict[BarKey, BarBuffer] = field(default_factory=dict)
    appended: dict[TableName, list[Row]] = field(default_factory=dict)
    small: dict[TableName, dict[ContractKey, list[Row]]] = field(default_factory=dict)

    def add_bar(self, values: Sequence[object]) -> None:
        key = (str(values[0]), values[2].year)
        self.bars.setdefault(key, BarBuffer()).append(values)

    def append(self, table: TableName, row: Row) -> None:
        self.appended.setdefault(table, []).append(row)

    def put(self, table: TableName, contract: ContractKey, rows: Sequence[Row]) -> None:
        self.small.setdefault(table, {})[contract] = list(rows)

    def rows(self, table: TableName, contract: ContractKey, state: TableState) -> list[Row]:
        current = self.small.get(table, {}).get(contract)
        if current is not None:
            return current
        return [dict(row) for row in state.contract_rows(table, contract)]

    @property
    def changed(self) -> bool:
        return bool(self.bars or any(self.appended.values()) or self.small)


@dataclass(slots=True)
class BarIndex:
    """Lookup into Arrow columns; one small value object per bar asked for."""

    times: list[int]
    columns: tuple[pa.Array, ...]

    @classmethod
    def from_table(cls, table: pa.Table) -> BarIndex:
        times = pc.cast(table["ts"], pa.int64()).to_pylist()
        columns = tuple(table[name] for name in ("open", "high", "low", "close", "volume"))
        return cls(times, columns)

    def get(self, ts: int) -> BarValues | None:
        position = bisect_left(self.times, ts)
        if position >= len(self.times) or self.times[position] != ts:
            return None
        return BarValues(ts, *(column[position].as_py() for column in self.columns))


@dataclass(slots=True)
class TableState:
    """One open commit over the current generation; older rows are read from their files."""

    data_dir: Path
    manifest: FileManifest
    bars: dict[BarKey, BarBuffer] = field(default_factory=dict)
    appended: dict[TableName, list[Row]] = field(default_factory=dict)
    replaced: dict[TableName, dict[ContractKey, list[Row]]] = field(default_factory=dict)
    bar_paths: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)
    small_paths: dict[tuple[TableName, ContractKey], tuple[str, ...]] = field(
        default_factory=dict, repr=False
    )
    _bars: dict[ContractKey, pa.Table] = field(default_factory=dict, repr=False)
    _small_rows: dict[tuple[TableName, ContractKey], tuple[Row, ...]] = field(
        default_factory=dict, repr=False
    )

    @classmethod
    def load(cls, store: BarStore) -> TableState:
        manifest = store.current()
        state = cls(store.config.data_dir, manifest)
        state.bar_paths = state._index_bar_paths()
        state.small_paths = state._index_small_paths()
        return state

    def staged(self, updates: StateUpdates) -> TableState:
        bars_cache = dict(self._bars)
        bars = self.bars
        if updates.bars:
            bars = {key: buffer.copy() for key, buffer in self.bars.items()}
        for key, buffer in updates.bars.items():
            incoming = buffer.table()
            for contract in buffer.contracts():
                cached = bars_cache.get(contract)
                if cached is None:
                    continue
                mask = pc.and_(
                    pc.equal(incoming["symbol"], contract[0]),
                    pc.equal(incoming["expiry"], contract[1]),
                )
                bars_cache[contract] = _merge_rows(cached, incoming.filter(mask))
            current = bars.get(key)
            if current is None:
                bars[key] = buffer.copy()
            else:
                for name, values in buffer.columns.items():
                    current.columns[name].extend(values)
        staged = TableState(
            data_dir=self.data_dir,
            manifest=self.manifest,
            bars=bars,
            appended=self.appended,
            replaced=self.replaced,
            bar_paths=self.bar_paths,
            small_paths=self.small_paths,
            _bars=bars_cache,
            _small_rows=dict(self._small_rows),
        )
        for table, rows_to_add in updates.appended.items():
            staged.appended = {
                **staged.appended,
                table: [*staged.appended.get(table, ()), *rows_to_add],
            }
        for table, groups in updates.small.items():
            staged.replaced = {
                **staged.replaced,
                table: {**staged.replaced.get(table, {}), **groups},
            }
        touched = set(updates.appended) | set(updates.small)
        staged._small_rows = {
            key: value for key, value in staged._small_rows.items() if key[0] not in touched
        }
        return staged

    def after_commit(self, manifest: FileManifest) -> TableState:
        state = TableState(manifest=manifest, data_dir=self.data_dir)
        state.bar_paths = state._index_bar_paths()
        state.small_paths = state._index_small_paths()
        return state

    @property
    def dirty_bars(self) -> set[BarKey]:
        return set(self.bars)

    @property
    def dirty_small(self) -> dict[TableName, set[ContractKey]]:
        dirty: dict[TableName, set[ContractKey]] = {}
        for table, new_rows in self.appended.items():
            dirty[table] = {(str(row["symbol"]), str(row["expiry"])) for row in new_rows}
        for table, groups in self.replaced.items():
            dirty.setdefault(table, set()).update(groups)
        return dirty

    def to_updates(self) -> dict[TableName, pa.Table | GroupedTable | GroupedBars]:
        result: dict[TableName, pa.Table | GroupedTable | GroupedBars] = {}
        if self.bars:
            groups = {key: _merge_rows(self._year_table(key), new.table()) for key, new in self.bars.items()}
            result[TableName.BARS] = GroupedBars(groups)
        for table, groups in self.dirty_small.items():
            result[table] = GroupedTable(
                {contract: _small_table(table, self.contract_rows(table, contract)) for contract in groups}
            )
        return result

    def contract_rows(self, table: TableName, contract: ContractKey) -> tuple[Row, ...]:
        replaced = self.replaced.get(table, {}).get(contract)
        if replaced is not None:
            return tuple(replaced)
        key = (table, contract)
        cached = self._small_rows.get(key)
        if cached is None:
            cached = (*self._read_small(table, contract), *self._pending_small(table, contract))
            self._small_rows[key] = cached
        return cached

    def bar_index(self, symbol: str, expiry: str) -> BarIndex:
        return BarIndex.from_table(self._contract_table(symbol, expiry))

    def context_rows(
        self,
        symbol: str,
        expiry: str,
        batch: Sequence[QualityBar],
        ctx: ContractContext,
    ) -> tuple[Row, ...]:
        table = self._contract_table(symbol, expiry)
        if table.num_rows == 0:
            return ()
        selected_days = self._quality_days(table, batch, ctx)
        values = pa.array(sorted(selected_days), type=TABLE_SCHEMAS[TableName.BARS].field("trade_date").type)
        return tuple(rows(table.filter(pc.is_in(table["trade_date"], value_set=values)), TableName.BARS))

    def day_ts(self, symbol: str, expiry: str, day: date) -> tuple[int, ...]:
        selected = self._day_table(symbol, expiry, day)
        if selected is None:
            return ()
        return tuple(pc.cast(selected["ts"], pa.int64()).to_pylist())

    def day_values(self, symbol: str, expiry: str, day: date) -> dict[int, BarValues]:
        selected = self._day_table(symbol, expiry, day)
        if selected is None:
            return {}
        times = pc.cast(selected["ts"], pa.int64()).to_pylist()
        columns = [selected[name].to_pylist() for name in ("open", "high", "low", "close", "volume")]
        return {moment: BarValues(moment, *values) for moment, *values in zip(times, *columns, strict=True)}

    def _day_table(self, symbol: str, expiry: str, day: date) -> pa.Table | None:
        table = self._contract_table(symbol, expiry)
        if table.num_rows == 0:
            return None
        return table.filter(pc.equal(table["trade_date"], day))

    def _quality_days(
        self,
        table: pa.Table,
        batch: Sequence[QualityBar],
        ctx: ContractContext,
    ) -> set[date]:
        checks = ctx.instrument.checks
        days = pc.unique(table["trade_date"]).to_pylist()
        keep: set[date] = set()
        for day in sorted(batch_minutes(batch, ctx)):
            position = bisect_left(days, day)
            keep.update(days[max(0, position - checks.volume_spike_days) : position])
        counts = sorted(pc.value_counts(table["trade_date"]).to_pylist(), key=lambda item: item["values"])
        tail_size = max(checks.outlier_window, checks.stale_minutes + 1)
        count = 0
        for entry in reversed(counts):
            keep.add(entry["values"])
            count += int(entry["counts"])
            if count >= tail_size:
                break
        return keep

    def _contract_table(self, symbol: str, expiry: str) -> pa.Table:
        key = (symbol, expiry)
        cached = self._bars.get(key)
        if cached is not None:
            return cached
        frames = [
            _read(self.data_dir / path, TableName.BARS, [("expiry", "=", expiry)])
            for path in self.bar_paths.get(symbol, ())
        ]
        frames = [frame for frame in frames if frame.num_rows]
        for buffer in self.bars.values():
            table = buffer.table()
            mask = pc.and_(pc.equal(table["symbol"], symbol), pc.equal(table["expiry"], expiry))
            pending = table.filter(mask)
            if pending.num_rows:
                frames.append(pending)
        table = _concat_bars(frames)
        self._bars[key] = table
        return table

    def _year_table(self, key: BarKey) -> pa.Table | None:
        paths = [
            path
            for path in self.bar_paths.get(key[0], ())
            if bar_group(path) is not None and int(bar_group(path)[1]) == key[1]
        ]
        frames = [_read(self.data_dir / path, TableName.BARS) for path in paths]
        return _concat_bars(frames) if frames else None

    def _index_bar_paths(self) -> dict[str, tuple[str, ...]]:
        result: dict[str, list[str]] = {}
        for path in self.manifest.tables[TableName.BARS]:
            group = bar_group(path)
            if group is not None:
                result.setdefault(unquote(group[0]), []).append(path)
        return {symbol: tuple(paths) for symbol, paths in result.items()}

    def _index_small_paths(self) -> dict[tuple[TableName, ContractKey], tuple[str, ...]]:
        result: dict[tuple[TableName, ContractKey], list[str]] = {}
        for table in TABLE_NAMES:
            if table is TableName.BARS:
                continue
            for path in self.manifest.tables[table]:
                group = small_group(path, table)
                if group is not None:
                    result.setdefault((table, group), []).append(path)
        return {key: tuple(paths) for key, paths in result.items()}

    def _read_small(self, table: TableName, contract: ContractKey) -> tuple[Row, ...]:
        paths = self.small_paths.get((table, contract), ())
        frames = [_read(self.data_dir / path, table) for path in paths]
        return tuple(rows(_concat(frames, table), table))

    def _pending_small(self, table: TableName, contract: ContractKey) -> list[Row]:
        appended = self.appended.get(table, ())
        return [
            normalize_row(dict(row), NS_FIELDS[table])
            for row in appended
            if (str(row["symbol"]), str(row["expiry"])) == contract
        ]


def _read(path: Path, table: TableName, filters: list[tuple[str, str, object]] | None = None) -> pa.Table:
    if filters:
        values = pq.read_table(path, filters=filters, partitioning=NO_PARTITIONING)
    else:
        values = pq.ParquetFile(path).read()
    return values.cast(TABLE_SCHEMAS[table])


def _concat(frames: list[pa.Table], table: TableName) -> pa.Table:
    if not frames:
        return pa.Table.from_pylist([], schema=TABLE_SCHEMAS[table])
    return frames[0] if len(frames) == 1 else pa.concat_tables(frames)


def _concat_bars(frames: list[pa.Table]) -> pa.Table:
    if not frames:
        return pa.Table.from_pylist([], schema=TABLE_SCHEMAS[TableName.BARS])
    table = frames[0] if len(frames) == 1 else pa.concat_tables(frames)
    return table.sort_by([("ts", "ascending")])


def _small_table(table: TableName, values: Sequence[Row]) -> pa.Table:
    return pa.Table.from_pylist(list(values), schema=TABLE_SCHEMAS[table])


def _merge_rows(table: pa.Table | None, incoming: pa.Table) -> pa.Table:
    if table is None or table.num_rows == 0:
        return incoming.sort_by([("ts", "ascending")])
    times = pc.cast(incoming["ts"], pa.int64()).to_pylist()
    first_existing = to_ns(table["ts"][0].as_py())
    last_existing = to_ns(table["ts"][-1].as_py())
    if min(times) > last_existing:
        combined = pa.concat_tables((table, incoming))
    elif max(times) < first_existing:
        combined = pa.concat_tables((incoming, table))
    else:
        expiries = pc.unique(incoming["expiry"]).to_pylist()
        ts_values = pa.array(times, type=TABLE_SCHEMAS[TableName.BARS].field("ts").type)
        keep = pa.array([True] * table.num_rows)
        for expiry in expiries:
            duplicate = pc.and_(pc.equal(table["expiry"], expiry), pc.is_in(table["ts"], value_set=ts_values))
            keep = pc.and_(keep, pc.invert(duplicate))
        combined = pa.concat_tables((table.filter(keep), incoming))
    return combined.sort_by([("ts", "ascending")])


def rows(table: pa.Table, name: TableName) -> list[Row]:
    values = table
    for field_name in NS_FIELDS[name]:
        index = values.schema.get_field_index(field_name)
        if index < 0 or not pa.types.is_timestamp(values.schema.field(index).type):
            continue
        values = values.set_column(
            index,
            pa.field(field_name, pa.int64()),
            pc.cast(values[field_name], pa.int64()),
        )
    return values.to_pylist()


def normalize_row(row: Row, fields: tuple[str, ...]) -> Row:
    for name in fields:
        value = row.get(name)
        if isinstance(value, datetime):
            row[name] = to_ns(value)
    return row


def marks_from_rows(values: Sequence[Row]) -> dict[tuple[str, str, date], Row]:
    return {(str(row["symbol"]), str(row["expiry"]), row["trade_date"]): row for row in values}


def flag_count(updates: StateUpdates) -> int:
    pending = sum(1 for buffer in updates.bars.values() for flags in buffer.columns["flags"] if flags)
    small = sum(
        1 for table in updates.small.values() for rows in table.values() for row in rows if row.get("flags")
    )
    return pending + small
