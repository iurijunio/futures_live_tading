from __future__ import annotations

import shutil
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from bridge_client import ClientConfig
from contracts.bar_store import (
    SCHEMA_VERSION,
    ContractKey,
    FetchRecord,
    FlagCounts,
    MarkFinal,
    StatusDay,
    StatusReport,
    StatusReportResult,
    StoreMessage,
    WriteBars,
    WriteResult,
    decode_message,
    encode_message,
)
from contracts.bars import BAR_HISTORY, BarMessage
from contracts.bars import SCHEMA_VERSION as BAR_SCHEMA_VERSION
from contracts.reference import ReferenceData, load_reference
from contracts.subjects import BAR_STORE_MARK_FINAL, BAR_STORE_STATUS, BAR_STORE_WRITE
from domain.bar_status import DayKind, DayStatus
from domain.bars import NS_PER_MINUTE, to_ns
from domain.calendar import expected_minutes
from domain.registry import Registry
from history_backfill.windows import ContractWindow

ROOT = Path(__file__).resolve().parents[3]
MARKET = ROOT / "config" / "market"
TEST_SYMBOL = "ZZZZ"
TEST_EXPIRY = "2026-04"
TEST_DAY = date(2026, 4, 1)
START_NS = 1_775_577_600_000_000_000
FIXED_NS = 1_775_616_000_000_000_000


def session_bounds(
    reference: ReferenceData, day: date = TEST_DAY, symbol: str = TEST_SYMBOL
) -> tuple[int, int]:
    schedule = reference.calendar_groups[reference.registry.get(symbol).calendar_group]
    session = expected_minutes(day, schedule)
    return to_ns(session[0].start), to_ns(session[-1].end)


def make_market(path: Path, *, months: tuple[int, ...] = (4,)) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "holidays").mkdir(exist_ok=True)
    shutil.copy2(MARKET / "calendar_groups.toml", path / "calendar_groups.toml")
    for source in (MARKET / "holidays").glob("*.toml"):
        shutil.copy2(source, path / "holidays" / source.name)
    (path / "instruments.toml").write_text(_instruments(months), encoding="utf-8")
    return path


def _instruments(months: tuple[int, ...]) -> str:
    listed = ", ".join(str(month) for month in months)
    return f"""schema_version = 1

[[instruments]]
symbol = "{TEST_SYMBOL}"
tick_size = "0.25"
point_value = "2"
calendar_group = "equity_index"
listed_months = [{listed}]
expiry_rule = "third_friday"
expiry_time = "09:30"
expiry_time_checked = true

[instruments.checks]
outlier_multiple = 10
outlier_window = 60
volume_spike_multiple = 10
volume_spike_days = 20
stale_minutes = 5
final_day_change_limit = "0.05"
"""


def reference_from(path: Path) -> ReferenceData:
    return load_reference(path)


def client_config(market_dir: Path, port: int, **overrides: object) -> ClientConfig:
    values: dict[str, object] = {
        "token": "test-token",
        "host": "127.0.0.1",
        "port": port,
        "market_dir": market_dir,
        "connect_timeout": 0.5,
        "history_timeout": 0.2,
        "reconnect_base_delay": 0.01,
    }
    values.update(overrides)
    return ClientConfig(**values)  # type: ignore[arg-type]


def bar(ts: int, **overrides: Any) -> BarMessage:
    price = int(overrides.pop("price", 1_000_000))
    values: dict[str, Any] = {
        "schema_version": BAR_SCHEMA_VERSION,
        "symbol": TEST_SYMBOL,
        "expiry": TEST_EXPIRY,
        "ts": ts,
        "open": price,
        "high": price + 25,
        "low": price - 25,
        "close": price,
        "volume": 100,
        "source": BAR_HISTORY,
    }
    values.update(overrides)
    return BarMessage(**values)


def fetch_record(start: int, end: int, **overrides: Any) -> FetchRecord:
    values: dict[str, Any] = {
        "caller": "history_backfill",
        "requested_start": start,
        "requested_end": end,
        "connection": "provider",
        "connected_before": True,
        "connected_after": True,
        "complete": True,
        "fetched_at": FIXED_NS,
    }
    values.update(overrides)
    return FetchRecord(**values)


def contract_key() -> ContractKey:
    return ContractKey(TEST_SYMBOL, TEST_EXPIRY)


def write_message(bars: Sequence[BarMessage], **overrides: Any) -> WriteBars:
    values: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "contract": contract_key(),
        "fetch_record": fetch_record(START_NS, START_NS + len(bars) * NS_PER_MINUTE),
        "force": False,
        "bars": list(bars),
    }
    values.update(overrides)
    return WriteBars(**values)


def write_result(**overrides: Any) -> WriteResult:
    values: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "inserted": 1,
        "corrected": 0,
        "unchanged": 0,
        "flags": FlagCounts(0, 0, 0, 0, 0, 0, 0),
        "calendar_mismatch": [],
        "forced": False,
        "generation": 1,
    }
    values.update(overrides)
    return WriteResult(**values)


def final_message(day: date, **overrides: Any) -> MarkFinal:
    values: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "contract": contract_key(),
        "trade_date": day.isoformat(),
        "fetch_record": fetch_record(START_NS, START_NS + NS_PER_MINUTE),
    }
    values.update(overrides)
    return MarkFinal(**values)


def status_day(day: date, status: DayStatus, **overrides: Any) -> StatusDay:
    values: dict[str, Any] = {
        "trade_date": day.isoformat(),
        "status": status,
        "kind": DayKind.NORMAL,
        "reason": None,
        "calendar_row": None,
        "minutes": [],
    }
    values.update(overrides)
    return StatusDay(**values)


def report_message(first: date, last: date) -> StatusReport:
    return StatusReport(
        schema_version=SCHEMA_VERSION,
        contract=contract_key(),
        first_trade_date=first.isoformat(),
        last_trade_date=last.isoformat(),
        as_of=FIXED_NS,
    )


def status_result(days: Sequence[StatusDay]) -> StatusReportResult:
    return StatusReportResult(schema_version=SCHEMA_VERSION, days=list(days))


class FakeBus:
    """Records requests and returns replies scripted by the test."""

    def __init__(self, registry: Registry) -> None:
        self.registry = registry
        self.requests: list[tuple[str, bytes]] = []
        self.replies: list[bytes] = []
        self.published: list[tuple[str, bytes]] = []

    def reply_with(self, *messages: StoreMessage) -> None:
        self.replies.extend(encode_message(message, self.registry) for message in messages)

    async def request(self, subject: str, payload: bytes) -> bytes:
        self.requests.append((subject, payload))
        if not self.replies:
            raise AssertionError(f"no scripted reply for {subject}")
        return self.replies.pop(0)

    async def publish(self, subject: str, payload: bytes) -> None:
        self.published.append((subject, payload))


def decode_requests(bus: FakeBus, registry: Registry) -> list[object]:
    return [
        decode_message(payload, registry)
        for subject, payload in bus.requests
        if subject in (BAR_STORE_WRITE, BAR_STORE_MARK_FINAL, BAR_STORE_STATUS)
    ]


def windows_for(reference: ReferenceData) -> ContractWindow:
    return ContractWindow(reference)
