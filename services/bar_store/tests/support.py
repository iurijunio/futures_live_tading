from __future__ import annotations

import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import msgspec
import pyarrow as pa
import pyarrow.parquet as pq
from bar_store.bus import BusHandlers
from bar_store.storage import BarStore
from bar_store.storage.errors import StorageError
from contracts.bar_files import TABLE_SCHEMAS, TableName, current_files
from contracts.bar_store import (
    SCHEMA_VERSION,
    ContractKey,
    FetchRecord,
    LastTsResult,
    MarkFinal,
    MarkFinalResult,
    StatusReportResult,
    StoreError,
    WriteBars,
    WriteResult,
    decode_message,
)
from contracts.bars import BarMessage
from contracts.reference import load_reference
from contracts.subjects import (
    BAR_STORE_BATCH,
    BAR_STORE_LAST_TS,
    BAR_STORE_MARK_FINAL,
    BAR_STORE_STATUS,
    BAR_STORE_WRITE,
)
from domain.bar_status import FetchCoverage, MinuteStatus
from domain.calendar import MinuteRange, WeeklySchedule, expected_minutes


class SimulatedCrashError(StorageError):
    """Test hook that stops a commit before the manifest switch."""


ROOT = Path(__file__).resolve().parents[3]
MARKET = ROOT / "config" / "market"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
MINUTE = timedelta(minutes=1)
TEST_SYMBOL = "ZZZZ"
FRESH_SYMBOL = "FRESH"
BENCH_SYMBOL = "BENCH"
ROLL_SYMBOL = "ROLL"
TEST_EXPIRY = "2026-04"
FIXED_NOW = datetime(2026, 4, 20, 12, tzinfo=UTC)
SOURCE = "https://www.cmegroup.com/tools-information/holiday-calendar.html"


@dataclass(frozen=True, slots=True)
class ServiceBundle:
    store: BarStore
    writer: object
    handlers: BusHandlers
    bus: FakeBus


class FakeBus:
    """Routes encoded subjects to the real handlers without a NATS server."""

    def __init__(self, handlers: BusHandlers) -> None:
        self.handlers = handlers

    def request(self, subject: str, payload: bytes) -> bytes:
        if subject == BAR_STORE_WRITE:
            return self.handlers.write(payload)
        if subject == BAR_STORE_MARK_FINAL:
            return self.handlers.mark_final(payload)
        if subject == BAR_STORE_BATCH:
            return self.handlers.batch(payload)
        if subject == BAR_STORE_LAST_TS:
            return self.handlers.last_ts(payload)
        if subject == BAR_STORE_STATUS:
            return self.handlers.status(payload)
        raise AssertionError(f"unexpected subject {subject}")


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


def make_market(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "holidays").mkdir(exist_ok=True)
    shutil.copy2(MARKET / "calendar_groups.toml", path / "calendar_groups.toml")
    for source in (MARKET / "holidays").glob("*.toml"):
        shutil.copy2(source, path / "holidays" / source.name)
    (path / "instruments.toml").write_text(_instruments(), encoding="utf-8")
    return path


def _instruments() -> str:
    rows = []
    for symbol, months, rule, expiry_time in (
        (TEST_SYMBOL, (4,), "third_friday", "09:30"),
        (FRESH_SYMBOL, (4,), "third_friday", "09:30"),
        (BENCH_SYMBOL, tuple(range(1, 13)), "third_last_business_day", "17:00"),
        (ROLL_SYMBOL, (1,), "third_friday", "09:30"),
    ):
        rows.append(
            f"""
[[instruments]]
symbol = "{symbol}"
tick_size = "0.25"
point_value = "2"
calendar_group = "equity_index"
listed_months = {list(months)}
expiry_rule = "{rule}"
expiry_time = "{expiry_time}"
expiry_time_checked = true

[instruments.checks]
outlier_multiple = 10
outlier_window = 60
volume_spike_multiple = 10
volume_spike_days = 20
stale_minutes = 5
final_day_change_limit = "0.05"
"""
        )
    return "schema_version = 1\n" + "\n".join(rows)


def reference_from(path: Path) -> object:
    return load_reference(path)


def bar(ts: int, **overrides: Any) -> BarMessage:
    price = int(overrides.pop("price", 1_000_000))
    values: dict[str, Any] = {
        "schema_version": 2,
        "symbol": TEST_SYMBOL,
        "expiry": TEST_EXPIRY,
        "ts": ts,
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "volume": 100,
        "source": "history",
    }
    values.update(overrides)
    return BarMessage(**values)


def fetch(start: int, end: int, **overrides: Any) -> FetchRecord:
    values: dict[str, Any] = {
        "caller": "history-backfill",
        "requested_start": start,
        "requested_end": end,
        "connection": "provider",
        "connected_before": True,
        "connected_after": True,
        "complete": True,
        "fetched_at": end,
    }
    values.update(overrides)
    return FetchRecord(**values)


def write_message(
    bars: Iterable[BarMessage],
    *,
    record: FetchRecord | None = None,
    symbol: str = TEST_SYMBOL,
    expiry: str = TEST_EXPIRY,
    force: bool = False,
) -> WriteBars:
    values = tuple(bars)
    first = values[0].ts if values else 0
    last = values[-1].ts + int(MINUTE.total_seconds() * 1_000_000_000) if values else 0
    return WriteBars(
        schema_version=SCHEMA_VERSION,
        contract=ContractKey(symbol, expiry),
        fetch_record=record or fetch(first, last),
        force=force,
        bars=list(values),
    )


def final_message(day: date, **overrides: Any) -> MarkFinal:
    fetched_at = int(overrides.pop("fetched_at"))
    start = overrides.pop("start", None)
    end = overrides.pop("end", None)
    symbol = str(overrides.pop("symbol", TEST_SYMBOL))
    expiry = str(overrides.pop("expiry", TEST_EXPIRY))
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    return MarkFinal(
        schema_version=SCHEMA_VERSION,
        contract=ContractKey(symbol, expiry),
        trade_date=day.isoformat(),
        fetch_record=fetch(
            to_ns(midnight if start is None else start),
            to_ns(midnight + timedelta(days=1) if end is None else end),
            fetched_at=fetched_at,
        ),
    )


def session_bars(day: date, schedule: WeeklySchedule, **overrides: Any) -> tuple[BarMessage, ...]:
    count = overrides.pop("count", None)
    symbol = str(overrides.pop("symbol", TEST_SYMBOL))
    expiry = str(overrides.pop("expiry", TEST_EXPIRY))
    price = int(overrides.pop("price", 1_000_000))
    volume = int(overrides.pop("volume", 100))
    values: list[BarMessage] = []
    for minute_range in expected_minutes(day, schedule):
        current = minute_range.start
        while current < minute_range.end:
            values.append(bar(to_ns(current), symbol=symbol, expiry=expiry, price=price, volume=volume))
            current += MINUTE
    return tuple(values[:count] if count is not None else values)


def decode(payload: bytes) -> object:
    return decode_message(payload, load_reference(MARKET))


def result_from(payload: bytes) -> WriteResult:
    result = decode(payload)
    assert isinstance(result, WriteResult)
    return result


def error_from(payload: bytes) -> StoreError:
    error = decode(payload)
    assert isinstance(error, StoreError)
    return error


def mark_result_from(payload: bytes) -> MarkFinalResult:
    result = decode(payload)
    assert isinstance(result, MarkFinalResult)
    return result


def last_ts_result_from(payload: bytes) -> LastTsResult:
    result = decode(payload)
    assert isinstance(result, LastTsResult)
    return result


def report_from(payload: bytes) -> StatusReportResult:
    result = decode(payload)
    assert isinstance(result, StatusReportResult)
    return result


def missing_status(ranges: Sequence[object]) -> tuple[MinuteRange, ...]:
    return tuple(
        item.ranges
        for status in ranges
        if getattr(status, "status", None) is MinuteStatus.MISSING
        for item in (status,)
    )


def coverage_of(ranges: Sequence[MinuteRange]) -> FetchCoverage:
    return FetchCoverage(tuple(ranges))


def encode(message: object) -> bytes:
    return msgspec.json.encode(message)


def _normalize_row(row: dict[str, object], schema: pa.Schema) -> dict[str, object]:
    for field in schema:
        value = row[field.name]
        if pa.types.is_timestamp(field.type) and isinstance(value, datetime):
            row[field.name] = to_ns(value)
    return row


def table_rows(data_dir: Path, table: TableName) -> list[dict[str, object]]:
    manifest = current_files(data_dir)
    if manifest is None:
        return []
    rows: list[dict[str, object]] = []
    schema = TABLE_SCHEMAS[table]
    for path in manifest.tables[table]:
        values = pq.ParquetFile(data_dir / path).read().cast(schema)
        for row in values.to_pylist():
            rows.append(_normalize_row(row, schema))
    return rows


def storage_snapshot(data_dir: Path) -> tuple[int, tuple[tuple[str, bytes], ...]]:
    manifest = current_files(data_dir)
    assert manifest is not None
    files = tuple(
        sorted(
            (
                path,
                (data_dir / path).read_bytes(),
            )
            for paths in manifest.tables.values()
            for path in paths
        )
    )
    return manifest.generation, files
