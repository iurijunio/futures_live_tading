from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from contracts.bar_files import TABLE_NAMES, TABLE_SCHEMAS, TableName
from domain.bar_quality import QualityBar

from bar_store.batch_write.context import batch_minutes
from bar_store.batch_write.models import ContractContext
from bar_store.storage import BarStore

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_FIELDS: dict[TableName, tuple[str, ...]] = {
    TableName.BARS: ("ts", "written_at"),
    TableName.FETCH_RECORDS: ("requested_start", "requested_end", "fetched_at"),
    TableName.CORRECTIONS: ("ts", "changed_at"),
    TableName.LOAD_LOG: ("requested_start", "requested_end", "first_ts", "last_ts", "written_at"),
    TableName.FINAL_MARKS: ("fetched_at", "marked_at", "changed_at"),
    TableName.KNOWN_GAPS: ("start", "end", "recorded_at", "filled_at"),
}
BarKey = tuple[str, int]
RowKey = tuple[str, str, int]


def _empty_small() -> dict[TableName, pa.Table]:
    return {
        table: pa.Table.from_pylist([], schema=TABLE_SCHEMAS[table])
        for table in TABLE_NAMES
        if table is not TableName.BARS
    }


def bar_path(symbol: str, year: int, generation: int) -> str:
    return f"symbol={quote(symbol, safe='')}/year={year:04d}/bars-{generation:012d}.parquet"


@dataclass(slots=True)
class StateUpdates:
    bars: dict[BarKey, list[dict[str, object]]] = field(default_factory=dict)
    replacements: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    appended: dict[TableName, list[dict[str, object]]] = field(default_factory=dict)
    replaced: dict[TableName, list[dict[str, object]]] = field(default_factory=dict)

    def add_bar(self, row: dict[str, object], old_path: str | None = None) -> None:
        if old_path is not None:
            self.replacements.setdefault(old_path, []).append(row)
            return
        key = (str(row["symbol"]), row["trade_date"].year)
        self.bars.setdefault(key, []).append(row)

    def append(self, table: TableName, row: dict[str, object]) -> None:
        self.appended.setdefault(table, []).append(row)

    def replace(self, table: TableName, rows: Sequence[dict[str, object]]) -> None:
        self.replaced[table] = list(rows)

    @property
    def changed(self) -> bool:
        return bool(self.bars or self.replacements or self.appended or self.replaced)


@dataclass(slots=True)
class BarIndex:
    table: pa.Table
    positions: dict[int, int]
    paths: dict[int, str | None]

    def get(self, ts: int) -> tuple[dict[str, object], str | None] | None:
        position = self.positions.get(ts)
        if position is None:
            return None
        row = rows(self.table.slice(position, 1), TableName.BARS)[0]
        return row, self.paths.get(ts)


@dataclass(slots=True)
class TableState:
    """Arrow tables behind one generation; a commit writes only the touched delta files."""

    bars: dict[BarKey, pa.Table] = field(default_factory=dict)
    small: dict[TableName, pa.Table] = field(default_factory=_empty_small)
    dirty_bars: set[BarKey] = field(default_factory=set)
    dirty_tables: set[TableName] = field(default_factory=set)
    indexes: dict[tuple[str, str], BarIndex] = field(default_factory=dict, repr=False)
    files: dict[str, pa.Table] = field(default_factory=dict, repr=False)
    row_paths: dict[RowKey, str | None] = field(default_factory=dict, repr=False)
    pending: dict[BarKey, pa.Table] = field(default_factory=dict, repr=False)
    corrections: dict[str, pa.Table] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, store: BarStore) -> TableState:
        manifest = store.current()
        data_dir = store.config.data_dir
        bars: dict[BarKey, pa.Table] = {}
        files: dict[str, pa.Table] = {}
        row_paths: dict[RowKey, str | None] = {}
        for path in manifest.tables[TableName.BARS]:
            values = pq.ParquetFile(data_dir / path).read()
            files[path] = values
            if values.num_rows == 0:
                continue
            symbol = str(values["symbol"][0].as_py())
            year = values["trade_date"][0].as_py().year
            key = (symbol, year)
            bars[key] = values if key not in bars else pa.concat_tables((bars[key], values))
            for row in rows(values, TableName.BARS):
                row_paths[(str(row["symbol"]), str(row["expiry"]), int(row["ts"]))] = path
        small: dict[TableName, pa.Table] = {}
        for table in TABLE_NAMES:
            if table is TableName.BARS:
                continue
            groups = [pq.ParquetFile(data_dir / path).read() for path in manifest.tables[table]]
            small[table] = (
                pa.concat_tables(groups) if groups else pa.Table.from_pylist([], TABLE_SCHEMAS[table])
            )
        return cls(bars=bars, small=small, files=files, row_paths=row_paths)

    def staged(self, updates: StateUpdates) -> TableState:
        bars = dict(self.bars)
        files = dict(self.files)
        row_paths = dict(self.row_paths)
        pending: dict[BarKey, pa.Table] = {}
        corrections: dict[str, pa.Table] = {}
        for key, rows in updates.bars.items():
            bars[key] = _merge_rows(bars.get(key), rows)
            pending[key] = _rows_table(rows)
        for path, rows in updates.replacements.items():
            corrected = _merge_rows(files.get(path), rows)
            corrections[path] = corrected
            files[path] = corrected
        small = dict(self.small)
        for table, rows in updates.appended.items():
            if rows:
                small[table] = _append_rows(small[table], table, rows)
        for table, rows in updates.replaced.items():
            small[table] = pa.Table.from_pylist(rows, schema=TABLE_SCHEMAS[table])
        return TableState(
            bars=bars,
            small=small,
            dirty_bars=set(updates.bars),
            dirty_tables=set(updates.appended) | set(updates.replaced),
            files=files,
            row_paths=row_paths,
            pending=pending,
            corrections=corrections,
        )

    def set_insert_paths(self, generation: int) -> None:
        for key in self.dirty_bars:
            path = bar_path(key[0], key[1], generation)
            for normalized in rows(self.pending[key], TableName.BARS):
                row_key = (
                    str(normalized["symbol"]),
                    str(normalized["expiry"]),
                    int(normalized["ts"]),
                )
                self.row_paths[row_key] = path

    def to_updates(self) -> dict[TableName, pa.Table]:
        result: dict[TableName, pa.Table] = {}
        if self.dirty_bars:
            result[TableName.BARS] = pa.concat_tables([self.pending[key] for key in sorted(self.dirty_bars)])
        for table in self.dirty_tables:
            result[table] = self.small[table]
        return result

    def small_rows(self, table: TableName) -> list[dict[str, object]]:
        return rows(self.small[table], table)

    def bar_index(self, symbol: str, expiry: str) -> BarIndex:
        key = (symbol, expiry)
        if key in self.indexes:
            return self.indexes[key]
        table = self._contract_table(symbol, expiry)
        values = pc.cast(table["ts"], pa.int64()).to_pylist()
        paths = {value: self.row_paths.get((symbol, expiry, value)) for value in values}
        positions = {value: index for index, value in enumerate(values)}
        self.indexes[key] = BarIndex(table, positions, paths)
        return self.indexes[key]

    def context_rows(
        self,
        symbol: str,
        expiry: str,
        batch: Sequence[QualityBar],
        ctx: ContractContext,
    ) -> tuple[dict[str, object], ...]:
        table = self._contract_table(symbol, expiry)
        if table.num_rows == 0:
            return ()
        ordered = table.sort_by([("ts", "ascending")])
        checks = ctx.instrument.checks
        tail_size = max(checks.outlier_window, checks.stale_minutes + 1)
        parts = [ordered.slice(max(0, ordered.num_rows - tail_size))]
        batch_days = sorted(batch_minutes(batch, ctx))
        days = sorted(set(pc.unique(table["trade_date"]).to_pylist()))
        keep: set[date] = set()
        for day in batch_days:
            position = bisect_left(days, day)
            keep.update(days[max(0, position - checks.volume_spike_days) : position])
        if keep:
            mask = pc.is_in(table["trade_date"], value_set=pa.array(sorted(keep), type=pa.date32()))
            parts.append(table.filter(mask))
        selected_rows: dict[int, dict[str, object]] = {}
        for row in rows(pa.concat_tables(parts), TableName.BARS):
            selected_rows[int(row["ts"])] = row
        return tuple(selected_rows[key] for key in sorted(selected_rows))

    def day_rows(self, symbol: str, expiry: str, day: date) -> tuple[dict[str, object], ...]:
        table = self._contract_table(symbol, expiry)
        mask = pc.equal(table["trade_date"], day)
        return rows(table.filter(mask), TableName.BARS)

    def has_flags(self, symbol: str, expiry: str, ts: int) -> bool:
        found = self.bar_index(symbol, expiry).get(ts)
        return bool(found and found[0]["flags"])

    def _contract_table(self, symbol: str, expiry: str) -> pa.Table:
        groups: list[pa.Table] = []
        for table in self.bars.values():
            if table.num_rows == 0:
                continue
            mask = pc.and_(pc.equal(table["symbol"], symbol), pc.equal(table["expiry"], expiry))
            groups.append(table.filter(mask))
        if not groups:
            return pa.Table.from_pylist([], schema=TABLE_SCHEMAS[TableName.BARS])
        return pa.concat_tables(groups).sort_by([("ts", "ascending")])


def _rows_table(rows: Sequence[dict[str, object]]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=TABLE_SCHEMAS[TableName.BARS])


def _append_rows(table: pa.Table, name: TableName, rows: Sequence[dict[str, object]]) -> pa.Table:
    incoming = pa.Table.from_pylist(rows, schema=TABLE_SCHEMAS[name])
    return pa.concat_tables((table, incoming), promote_options="default")


def _merge_rows(table: pa.Table | None, rows: Sequence[dict[str, object]]) -> pa.Table:
    incoming = _rows_table(rows)
    if table is None or table.num_rows == 0:
        return incoming.sort_by([("ts", "ascending")])
    expiries = {str(row["expiry"]) for row in rows}
    times = pa.array([row["ts"] for row in rows], type=TABLE_SCHEMAS[TableName.BARS].field("ts").type)
    keep = pa.array([True] * table.num_rows)
    for expiry in expiries:
        duplicate = pc.and_(pc.equal(table["expiry"], expiry), pc.is_in(table["ts"], value_set=times))
        keep = pc.and_(keep, pc.invert(duplicate))
    combined = pa.concat_tables((table.filter(keep), incoming))
    return combined.sort_by([("ts", "ascending")])


def rows(table: pa.Table, name: TableName) -> list[dict[str, object]]:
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


def normalize_row(row: dict[str, object], fields: tuple[str, ...]) -> dict[str, object]:
    for name in fields:
        value = row.get(name)
        if isinstance(value, datetime):
            row[name] = (value.astimezone(UTC) - EPOCH) // timedelta(microseconds=1) * 1_000
    return row
