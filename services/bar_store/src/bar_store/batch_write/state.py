from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from contracts.bar_files import TABLE_NAMES, TABLE_SCHEMAS, TableName
from domain.bar_quality import QualityBar
from domain.bars import to_ns

from bar_store.batch_write.context import batch_minutes
from bar_store.batch_write.models import ContractContext
from bar_store.storage import BarStore
from bar_store.storage.generation_writer import GroupedBars, GroupedTable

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
RowKey = tuple[str, str, int]
DayRows = dict[date, tuple[dict[str, object], ...]]


@dataclass(slots=True)
class StateUpdates:
    bars: dict[BarKey, list[dict[str, object]]] = field(default_factory=dict)
    appended: dict[TableName, list[dict[str, object]]] = field(default_factory=dict)
    small: dict[TableName, dict[ContractKey, list[dict[str, object]]]] = field(default_factory=dict)

    def add_bar(self, row: dict[str, object], old_path: str | None = None) -> None:
        del old_path  # bar files are always written whole per symbol-year
        key = (str(row["symbol"]), row["trade_date"].year)
        self.bars.setdefault(key, []).append(row)

    def append(self, table: TableName, row: dict[str, object]) -> None:
        self.appended.setdefault(table, []).append(row)

    def put(self, table: TableName, contract: ContractKey, rows: Sequence[dict[str, object]]) -> None:
        self.small.setdefault(table, {})[contract] = list(rows)

    def rows(self, table: TableName, contract: ContractKey, state: TableState) -> list[dict[str, object]]:
        current = self.small.get(table, {}).get(contract)
        if current is not None:
            return current
        return [dict(row) for row in state.contract_rows(table, contract)]

    @property
    def changed(self) -> bool:
        return bool(self.bars or any(self.appended.values()) or self.small)


@dataclass(slots=True)
class BarIndex:
    rows: dict[int, dict[str, object]]

    def get(self, ts: int) -> dict[str, object] | None:
        return self.rows.get(ts)


@dataclass(slots=True)
class TableState:
    """In-memory view of the current generation; commits write only touched groups."""

    bars: dict[BarKey, pa.Table] = field(default_factory=dict)
    small: dict[TableName, dict[ContractKey, tuple[dict[str, object], ...]]] = field(default_factory=dict)
    dirty_bars: set[BarKey] = field(default_factory=set)
    dirty_small: dict[TableName, set[ContractKey]] = field(default_factory=dict)
    contract_bar_keys: dict[ContractKey, set[BarKey]] = field(default_factory=dict, repr=False)
    contract_days: dict[ContractKey, DayRows] = field(default_factory=dict, repr=False)
    bar_rows: dict[ContractKey, dict[int, dict[str, object]]] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, store: BarStore) -> TableState:
        manifest = store.current()
        data_dir = store.config.data_dir
        bars: dict[BarKey, pa.Table] = {}
        contract_bar_keys: dict[ContractKey, set[BarKey]] = {}
        for path in manifest.tables[TableName.BARS]:
            values = pq.ParquetFile(data_dir / path).read()
            if values.num_rows == 0:
                continue
            symbol = str(values["symbol"][0].as_py())
            year = values["trade_date"][0].as_py().year
            key = (symbol, year)
            bars[key] = values if key not in bars else pa.concat_tables((bars[key], values))
            for expiry in pc.unique(values["expiry"]).to_pylist():
                if expiry is not None:
                    contract_bar_keys.setdefault((symbol, str(expiry)), set()).add(key)
        small: dict[TableName, dict[ContractKey, tuple[dict[str, object], ...]]] = {}
        for table in TABLE_NAMES:
            if table is TableName.BARS:
                continue
            groups: dict[ContractKey, list[dict[str, object]]] = {}
            for path in manifest.tables[table]:
                values = pq.ParquetFile(data_dir / path).read()
                for row in rows(values, table):
                    key = (str(row["symbol"]), str(row["expiry"]))
                    groups.setdefault(key, []).append(row)
            small[table] = {key: tuple(items) for key, items in groups.items()}
        return cls(bars=bars, small=small, contract_bar_keys=contract_bar_keys)

    def staged(self, updates: StateUpdates) -> TableState:
        bars = dict(self.bars)
        dirty_bars = self.dirty_bars | set(updates.bars)
        for key, new_rows in updates.bars.items():
            bars[key] = _merge_rows(bars.get(key), new_rows)
        small, new_dirty_small = self._staged_small(updates)
        dirty_small = {table: set(groups) for table, groups in self.dirty_small.items()}
        for table, groups in new_dirty_small.items():
            dirty_small.setdefault(table, set()).update(groups)
        staged = TableState(
            bars=bars,
            small=small,
            dirty_bars=dirty_bars,
            dirty_small=dirty_small,
            contract_bar_keys=self.contract_bar_keys,
            contract_days=dict(self.contract_days),
            bar_rows=dict(self.bar_rows),
        )
        for contract, new_rows in _rows_by_contract(updates.bars).items():
            if contract not in staged.contract_days:
                staged._ensure_contract(contract)
            else:
                staged.contract_days[contract] = dict(staged.contract_days[contract])
                staged.bar_rows[contract] = dict(staged.bar_rows[contract])
            staged._update_contract(contract, new_rows)
        return staged

    def _staged_small(
        self, updates: StateUpdates
    ) -> tuple[
        dict[TableName, dict[ContractKey, tuple[dict[str, object], ...]]],
        dict[TableName, set[ContractKey]],
    ]:
        small = dict(self.small)
        dirty: dict[TableName, set[ContractKey]] = {}
        tables = set(updates.appended) | set(updates.small)
        for table in tables:
            groups = dict(self.small.get(table, {}))
            pending = dirty.setdefault(table, set())
            appended: dict[ContractKey, list[dict[str, object]]] = {}
            for row in updates.appended.get(table, []):
                key = (str(row["symbol"]), str(row["expiry"]))
                appended.setdefault(key, []).append(normalize_row(dict(row), NS_FIELDS[table]))
            for contract, new_rows in appended.items():
                groups[contract] = (*groups.get(contract, ()), *new_rows)
                pending.add(contract)
            for contract, new_rows in updates.small.get(table, {}).items():
                groups[contract] = tuple(normalize_row(dict(row), NS_FIELDS[table]) for row in new_rows)
                pending.add(contract)
            small[table] = groups
        return small, dirty

    def to_updates(self) -> dict[TableName, pa.Table | GroupedTable | GroupedBars]:
        result: dict[TableName, pa.Table | GroupedTable | GroupedBars] = {}
        if self.dirty_bars:
            result[TableName.BARS] = GroupedBars({key: self.bars[key] for key in sorted(self.dirty_bars)})
        for table, groups in self.dirty_small.items():
            result[table] = GroupedTable(
                {contract: _small_table(table, self.small[table].get(contract, ())) for contract in groups}
            )
        return result

    def contract_rows(self, table: TableName, contract: ContractKey) -> tuple[dict[str, object], ...]:
        return self.small.get(table, {}).get(contract, ())

    def bar_index(self, symbol: str, expiry: str) -> BarIndex:
        key = (symbol, expiry)
        self._ensure_contract(key)
        return BarIndex(self.bar_rows.get(key, {}))

    def context_rows(
        self,
        symbol: str,
        expiry: str,
        batch: Sequence[QualityBar],
        ctx: ContractContext,
    ) -> tuple[dict[str, object], ...]:
        key = (symbol, expiry)
        self._ensure_contract(key)
        days = self.contract_days.get(key, {})
        if not days:
            return ()
        checks = ctx.instrument.checks
        dates = sorted(days)
        keep: set[date] = set()
        for day in sorted(batch_minutes(batch, ctx)):
            position = bisect_left(dates, day)
            keep.update(dates[max(0, position - checks.volume_spike_days) : position])
        tail_size = max(checks.outlier_window, checks.stale_minutes + 1)
        tail_dates: list[date] = []
        count = 0
        for day in reversed(dates):
            tail_dates.append(day)
            count += len(days[day])
            if count >= tail_size:
                break
        selected: dict[int, dict[str, object]] = {}
        for day in keep | set(tail_dates):
            for row in days[day]:
                selected[int(row["ts"])] = row
        return tuple(selected[ts] for ts in sorted(selected))

    def day_rows(self, symbol: str, expiry: str, day: date) -> tuple[dict[str, object], ...]:
        key = (symbol, expiry)
        self._ensure_contract(key)
        return self.contract_days.get(key, {}).get(day, ())

    def has_flags(self, symbol: str, expiry: str, ts: int) -> bool:
        found = self.bar_index(symbol, expiry).get(ts)
        return bool(found and found["flags"])

    def _ensure_contract(self, key: ContractKey) -> None:
        if key in self.contract_days:
            return
        days: dict[date, list[dict[str, object]]] = {}
        by_ts: dict[int, dict[str, object]] = {}
        for bar_key in self.contract_bar_keys.get(key, set()):
            table = self.bars.get(bar_key)
            if table is None or table.num_rows == 0:
                continue
            mask = pc.and_(pc.equal(table["symbol"], key[0]), pc.equal(table["expiry"], key[1]))
            filtered = table.filter(mask)
            if filtered.num_rows == 0:
                continue
            for row in rows(filtered, TableName.BARS):
                days.setdefault(row["trade_date"], []).append(row)
                by_ts[int(row["ts"])] = row
        self.contract_days[key] = {
            day: tuple(sorted(items, key=lambda item: int(item["ts"]))) for day, items in days.items()
        }
        self.bar_rows[key] = by_ts

    def _update_contract(self, key: ContractKey, new_rows: Sequence[dict[str, object]]) -> None:
        days = self.contract_days[key]
        by_ts = self.bar_rows[key]
        changed_days: dict[date, list[dict[str, object]]] = {}
        for row in new_rows:
            changed_days.setdefault(row["trade_date"], []).append(row)
            by_ts[int(row["ts"])] = row
        for day, day_rows in changed_days.items():
            current = {int(row["ts"]): row for row in days.get(day, ())}
            for row in day_rows:
                current[int(row["ts"])] = row
            days[day] = tuple(current[ts] for ts in sorted(current))


def _rows_by_contract(
    updates: dict[BarKey, list[dict[str, object]]],
) -> dict[ContractKey, list[dict[str, object]]]:
    result: dict[ContractKey, list[dict[str, object]]] = {}
    for bar_rows in updates.values():
        for row in bar_rows:
            contract = (str(row["symbol"]), str(row["expiry"]))
            result.setdefault(contract, []).append(row)
    return result


def _small_table(table: TableName, values: Sequence[dict[str, object]]) -> pa.Table:
    return pa.Table.from_pylist(list(values), schema=TABLE_SCHEMAS[table])


def _merge_rows(table: pa.Table | None, rows: Sequence[dict[str, object]]) -> pa.Table:
    incoming = pa.Table.from_pylist(rows, schema=TABLE_SCHEMAS[TableName.BARS])
    if table is None or table.num_rows == 0:
        return incoming.sort_by([("ts", "ascending")])
    times = [int(row["ts"]) for row in rows]
    first_existing = to_ns(table["ts"][0].as_py())
    last_existing = to_ns(table["ts"][-1].as_py())
    if min(times) > last_existing:
        return pa.concat_tables((table, incoming))
    if max(times) < first_existing:
        return pa.concat_tables((incoming, table))
    expiries = {str(row["expiry"]) for row in rows}
    ts_values = pa.array(times, type=TABLE_SCHEMAS[TableName.BARS].field("ts").type)
    keep = pa.array([True] * table.num_rows)
    for expiry in expiries:
        duplicate = pc.and_(pc.equal(table["expiry"], expiry), pc.is_in(table["ts"], value_set=ts_values))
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
            row[name] = to_ns(value)
    return row


def marks_from_rows(
    rows: Sequence[dict[str, object]],
) -> dict[tuple[str, str, date], dict[str, object]]:
    return {(str(row["symbol"]), str(row["expiry"]), row["trade_date"]): row for row in rows}


def flag_count(updates: StateUpdates) -> int:
    groups = [*updates.bars.values(), *[rows for table in updates.small.values() for rows in table.values()]]
    return sum(1 for group in groups for row in group if row.get("flags"))
