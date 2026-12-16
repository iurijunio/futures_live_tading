from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import TEST_EXPIRY, bar, make_market, status_day, status_result, write_result
from bridge_client import BridgeClientError, BridgeEvent
from contracts.alerts import AlertKind, BackfillAlert, decode_alert
from contracts.bar_store import (
    SCHEMA_VERSION,
    BatchDayResult,
    CommitBatch,
    CommitBatchResult,
    ContractKey,
    FlagCounts,
    MarkFinal,
    MarkFinalResult,
    StageBars,
    StageBarsResult,
    StatusDay,
    StatusReport,
    StoreError,
    StoreErrorCode,
    WriteBars,
    decode_message,
    encode_message,
    staged_match,
)
from contracts.bars import BarMessage
from contracts.reference import ReferenceData, load_reference
from domain.bar_status import DayStatus
from domain.bars import NS_PER_MINUTE, to_ns
from domain.calendar import session_close
from domain.registry import Registry
from history_backfill.main import Dependencies
from nats.errors import Error as NatsError

NS_PER_SECOND = 1_000_000_000
DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)

GROUPS = """schema_version = 1

[[calendar_groups]]
name = "equity_index"
timezone = "America/New_York"
open_weekdays = [6, 0, 1, 2, 3]
close_weekdays = [0, 1, 2, 3, 4]
open_time = "18:00"
close_time = "17:00"
break_start = "17:00"
break_end = "18:00"
market_wide_gap_minutes = 15

[[calendar_groups]]
name = "metals"
timezone = "America/New_York"
open_weekdays = [6, 0, 1, 2, 3]
close_weekdays = [0, 1, 2, 3, 4]
open_time = "18:00"
close_time = "13:00"
break_start = "17:00"
break_end = "18:00"
market_wide_gap_minutes = 15
"""

INSTRUMENTS = """schema_version = 1

[[instruments]]
symbol = "TSTA"
tick_size = "0.25"
point_value = "2"
calendar_group = "equity_index"
listed_months = [4, 7]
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

[[instruments]]
symbol = "TSTB"
tick_size = "0.25"
point_value = "2"
calendar_group = "metals"
listed_months = [3, 4]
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


def make_daily_market(path: Path) -> ReferenceData:
    market = make_market(path)
    (market / "calendar_groups.toml").write_text(GROUPS, encoding="utf-8")
    (market / "instruments.toml").write_text(INSTRUMENTS, encoding="utf-8")
    return load_reference(market)


def make_shared_close_market(path: Path) -> ReferenceData:
    market = make_market(path)
    groups = GROUPS.replace('close_time = "13:00"', 'close_time = "17:00"')
    (market / "calendar_groups.toml").write_text(groups, encoding="utf-8")
    (market / "instruments.toml").write_text(INSTRUMENTS, encoding="utf-8")
    return load_reference(market)


class StepClock:
    def __init__(self, now: int) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now

    def set(self, value: int) -> None:
        self.now = value

    def advance(self, seconds: float) -> None:
        self.now += int(seconds * NS_PER_SECOND)


class SleepRecorder:
    def __init__(self, clock: StepClock) -> None:
        self.clock = clock
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        self.clock.advance(seconds)


class FakeBridgeClient:
    """A bridge that answers with one bar per minute, unless told to fail."""

    def __init__(self, *, fail_attempts: int = 0, changed_after: int = 0, connect_failures: int = 0) -> None:
        self.events: asyncio.Queue[BridgeEvent] = asyncio.Queue()
        self.fail_attempts = fail_attempts
        self.changed_after = changed_after
        self.connect_failures = connect_failures
        self.connect_calls = 0
        self.attempts = 0
        self.calls: list[tuple[str, str, int, int]] = []

    async def connect(self) -> None:
        self.connect_calls += 1
        if self.connect_calls <= self.connect_failures:
            raise BridgeClientError("bridge has no listener")

    async def close(self) -> None:
        return None

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[BarMessage, ...]:
        self.calls.append((symbol, expiry, start, end))
        self.attempts += 1
        if self.attempts <= self.fail_attempts:
            raise BridgeClientError("bridge is not connected")
        price = 2_000_000 if self.changed_after and self.attempts > self.changed_after else 1_000_000
        return tuple(
            bar(start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry, price=price)
            for index in range((end - start) // NS_PER_MINUTE)
        )


class WindowFailureBridge(FakeBridgeClient):
    """Fails history calls whose 1-based call number is inside [fail_from, fail_until]."""

    def __init__(
        self,
        *,
        fail_from: int,
        fail_until: int,
        error: type[Exception] = BridgeClientError,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.fail_from = fail_from
        self.fail_until = fail_until
        self.error = error
        self.history_calls = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[BarMessage, ...]:
        self.history_calls += 1
        if self.fail_from <= self.history_calls <= self.fail_until:
            raise self.error("bridge is not connected")
        return await super().history(symbol, expiry, start, end)


@dataclass(frozen=True, slots=True)
class BusOptions:
    fail_requests: int = 0
    connect_failures: int = 0
    final_error_calls: frozenset[int] = frozenset()
    status_days: Mapping[tuple[str, str], Sequence[StatusDay]] = field(default_factory=dict)


class DailyBus:
    """A scripted store and alert bus that decodes real `contracts` messages."""

    def __init__(self, registry: Registry, options: BusOptions | None = None) -> None:
        self.registry = registry
        self.options = options or BusOptions()
        self.status_days = dict(self.options.status_days)
        self.status_requests: list[StatusReport] = []
        self.writes: list[WriteBars] = []
        self.finals: list[MarkFinal] = []
        self.published: list[tuple[str, BackfillAlert]] = []
        self.failures = 0
        self.connect_calls = 0
        self.staged: dict[str, list[StageBars]] = {}
        self.generations = 0

    async def connect(self) -> None:
        self.connect_calls += 1
        if self.connect_calls <= self.options.connect_failures:
            raise NatsError("no NATS servers available")

    async def close(self) -> None:
        return None

    async def request(self, subject: str, payload: bytes) -> bytes:
        if self.failures < self.options.fail_requests:
            self.failures += 1
            raise NatsError("NATS is unreachable")
        message = decode_message(payload, self.registry)
        if isinstance(message, StatusReport):
            self.status_requests.append(message)
            key = (message.contract.symbol, message.contract.expiry)
            first = date.fromisoformat(message.first_trade_date)
            last = date.fromisoformat(message.last_trade_date)
            days = [
                day
                for day in self.status_days.get(key, ())
                if first <= date.fromisoformat(day.trade_date) <= last
            ]
            marked = {
                item.trade_date for item in self.finals if (item.contract.symbol, item.contract.expiry) == key
            }
            # A final mark wins over a scripted day, as it does in bar_store.
            by_date = {day.trade_date: day for day in days}
            for day in marked:
                if first <= date.fromisoformat(day) <= last:
                    by_date[day] = status_day(date.fromisoformat(day), DayStatus.FINAL, final=True)
            return encode_message(status_result([by_date[item] for item in sorted(by_date)]), self.registry)
        if isinstance(message, WriteBars):
            self.writes.append(message)
            return encode_message(write_result(inserted=len(message.bars)), self.registry)
        if isinstance(message, MarkFinal):
            return self._final(message)
        if isinstance(message, StageBars):
            self.staged.setdefault(message.batch_id, []).append(message)
            result = StageBarsResult(SCHEMA_VERSION, message.batch_id, len(message.bars))
            return encode_message(result, self.registry)
        if isinstance(message, CommitBatch):
            return self._commit_batch(message)
        raise AssertionError(f"unexpected store subject: {subject}")

    async def publish(self, subject: str, payload: bytes) -> None:
        self.published.append((subject, decode_alert(payload)))

    def _final(self, message: MarkFinal) -> bytes:
        status, error_code, detail = self._apply_mark(message)
        if error_code is not None:
            return encode_message(StoreError(SCHEMA_VERSION, error_code, detail or ""), self.registry)
        return encode_message(MarkFinalResult(SCHEMA_VERSION, status or DayStatus.FINAL), self.registry)

    def _apply_mark(self, message: MarkFinal) -> tuple[DayStatus | None, StoreErrorCode | None, str | None]:
        if len(self.finals) in self.options.final_error_calls:
            return None, StoreErrorCode.STORAGE_FAILURE, "disk full"
        self.finals.append(message)
        return DayStatus.FINAL, None, None

    def _commit_batch(self, message: CommitBatch) -> bytes:
        staged = self.staged.pop(message.batch_id, [])
        if not staged_match(message, staged):
            error = StoreError(SCHEMA_VERSION, StoreErrorCode.UNKNOWN_BATCH, "staged days do not match")
            return encode_message(error, self.registry)
        marks = {
            (mark.contract.symbol, mark.contract.expiry, mark.trade_date): mark for mark in message.marks
        }
        entries: list[BatchDayResult] = []
        for stage in staged:
            key = (stage.contract.symbol, stage.contract.expiry, stage.trade_date)
            write = WriteBars(SCHEMA_VERSION, stage.contract, stage.fetch_record, stage.force, stage.bars)
            self.writes.append(write)
            mark = marks.pop(key, None)
            entries.append(self._batch_entry(stage.contract, stage.trade_date, len(stage.bars), mark))
        for mark in marks.values():
            entries.append(self._batch_entry(mark.contract, mark.trade_date, 0, mark))
        self.generations += 1
        result = CommitBatchResult(SCHEMA_VERSION, self.generations, entries)
        return encode_message(result, self.registry)

    def _batch_entry(
        self, contract: ContractKey, day_str: str, inserted: int, mark: object | None
    ) -> BatchDayResult:
        status = None
        error_code = None
        error_detail = None
        if mark is not None:
            message = MarkFinal(SCHEMA_VERSION, mark.contract, mark.trade_date, mark.fetch_record)
            status, error_code, error_detail = self._apply_mark(message)
        zeros = FlagCounts(0, 0, 0, 0, 0, 0, 0)
        return BatchDayResult(
            contract=contract,
            trade_date=day_str,
            status=status,
            error_code=error_code,
            error_detail=error_detail,
            inserted=inserted,
            corrected=0,
            unchanged=0,
            flags=zeros,
            calendar_mismatch=[],
            forced=False,
            generation=self.generations,
        )


TEST_FLOORS = (("TSTA", "2026-01-01"), ("TSTB", "2026-01-01"), ("ZZZZ", "2026-01-01"))


def config_text(path: Path, earliest: tuple[tuple[str, str], ...] = ()) -> Path:
    """Test floors keep the initial load to the 2026 contracts unless a test gives its own."""
    merged = dict(TEST_FLOORS)
    merged.update(dict(earliest))
    floors = "".join(f"{symbol} = {date}\n" for symbol, date in merged.items())
    path.write_text(
        """schema_version = 1

[bridge]
host = "127.0.0.1"
port = 9090
history_timeout = 0.5

[store]
nats_url = "nats://127.0.0.1:4222"
request_timeout = 0.5

[retry]
first_wait = 0.5
factor = 2.0
tries = 3

[schedule]
update_delay_hours = 15

[load]
max_bridge_failures = 3
request_months = 1

[load.earliest]
"""
        + floors,
        encoding="utf-8",
    )
    return path


@pytest.fixture(name="config_path")
def daily_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    return config_text(tmp_path / "history_backfill.toml")


def alerts(bus: DailyBus, kind: AlertKind) -> list[Any]:
    return [item for item in bus.published if item[1].kind is kind]


def logs(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def active_finals(bus: DailyBus, *, expiry: str | None = TEST_EXPIRY, day: date = DAY) -> list[Any]:
    return [
        item
        for item in bus.finals
        if item.trade_date == day.isoformat() and (expiry is None or item.contract.expiry == expiry)
    ]


def close_at(reference: ReferenceData, day: date = DAY) -> int:
    close = session_close(day, reference.calendar_groups["equity_index"], reference.holidays["equity_index"])
    assert close is not None
    return to_ns(close + UPDATE_DELAY)


def dependencies(
    bridge: FakeBridgeClient,
    bus: DailyBus,
    clock: StepClock,
    sleep: Any,
    stop: Callable[[], bool],
) -> Dependencies:
    return Dependencies(
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=sleep,
        stop=stop,
    )


@dataclass(frozen=True, slots=True)
class RunCase:
    config_path: Path
    market_dir: Path
    reference: ReferenceData
