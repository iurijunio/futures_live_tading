from __future__ import annotations

import asyncio
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import replace as dataclass_replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import msgspec
import pyarrow.parquet as pq
from bar_store.batch_write import BatchWriter
from bar_store.bus import BusHandlers
from bar_store.config import StorageConfig
from bar_store.status_report import StatusReader
from bar_store.storage import BarStore
from bridge_client import BridgeClient, ClientConfig, FakeBridge, FakeConfig, FakeConnection
from contracts.alerts import AlertKind, decode_alert
from contracts.bar_files import TABLE_SCHEMAS, TableName, current_files
from contracts.bar_store import (
    SCHEMA_VERSION,
    ContractKey,
    StatusReport,
    StatusReportResult,
    decode_message,
    encode_message,
)
from contracts.bars import BAR_HISTORY, BarMessage
from contracts.bars import SCHEMA_VERSION as BAR_SCHEMA_VERSION
from contracts.bridge import PROTOCOL_VERSION, BridgeErrorCode, HistoryRequest
from contracts.bridge import Error as BridgeError
from contracts.reference import ReferenceData, load_reference
from contracts.subjects import (
    BAR_STORE_BATCH,
    BAR_STORE_LAST_TS,
    BAR_STORE_MARK_FINAL,
    BAR_STORE_STATUS,
    BAR_STORE_WRITE,
)
from domain.bar_status import DayStatus
from domain.bars import NS_PER_MINUTE, to_ns
from domain.calendar import CalendarStatus, expected_minutes
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from history_backfill.windows import ContractWindow

ROOT = Path(__file__).resolve().parents[1]
SYMBOL = "MNQ"
CONTRACT_EXPIRY = "2026-06"
OLDER_EXPIRY = "2026-03"
FUTURE_EXPIRY = "2026-12"
FLOOR = {SYMBOL: date(2025, 1, 1)}
NOW = datetime(2026, 7, 1, 12, tzinfo=UTC)
NOW_NS = to_ns(NOW)
BARS_PER_DATA_DAY = 2
TRIES = 3
BRIDGE_FAILURE_LIMIT = 3
FIRST_RUN_ANSWERED = 2
BARS_PER_SESSION_MINUTE = NS_PER_MINUTE
HOLIDAY = date(2026, 4, 3)
EMPTY_DAY = date(2026, 4, 6)
CONTRACT_STOP = date(2026, 1, 1)
OLDER_STOP = date(2026, 1, 1)
GOOD_FRIDAY_BARS = 915
OLDER_EMPTY_EXPIRIES = {"2025-12", "2025-09", "2025-06"}

INSTRUMENTS = """schema_version = 1

[[instruments]]
symbol = "MNQ"
tick_size = "0.25"
point_value = "2"
calendar_group = "equity_index"
listed_months = [3, 6, 9, 12]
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


@dataclass(frozen=True)
class Session:
    config: StorageConfig
    store: BarStore
    writer: BatchWriter
    handlers: BusHandlers
    bus: InMemoryBus


class InMemoryBus:
    """Routes encoded bar-store subjects to the real handlers without NATS."""

    def __init__(self, handlers: BusHandlers) -> None:
        self.handlers = handlers
        self.published: list[tuple[str, bytes]] = []

    async def request(self, subject: str, payload: bytes) -> bytes:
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

    async def publish(self, subject: str, payload: bytes) -> None:
        self.published.append((subject, payload))


class ControlledBridge(FakeBridge):
    """FakeBridge that omits one hole from a wide request and can fail after N answers."""

    def __init__(
        self,
        config: FakeConfig,
        *,
        hole: tuple[int, int] | None = None,
        fail_after: int | None = None,
    ) -> None:
        super().__init__(config)
        self.hole = hole
        self.fail_after = fail_after
        self.answered = 0
        self.omitted_hole = False

    async def _answer_history(self, connection: FakeConnection, message: HistoryRequest) -> None:
        if self.fail_after is not None and self.answered >= self.fail_after:
            error = BridgeError(PROTOCOL_VERSION, message.request_id, BridgeErrorCode.REQUEST_FAILED, "stop")
            await connection.send(error)
            return
        if self._omits_hole(message):
            self.omitted_hole = True
            original = self.config
            key = (message.symbol, message.expiry)
            bars = tuple(item for item in original.history.get(key, ()) if not self._in_hole(item.ts))
            self.config = dataclass_replace(original, history={**original.history, key: bars})
            try:
                await super()._answer_history(connection, message)
                self.answered += 1
            finally:
                self.config = original
            return
        await super()._answer_history(connection, message)
        self.answered += 1

    def _omits_hole(self, message: HistoryRequest) -> bool:
        if self.hole is None or self.omitted_hole:
            return False
        start, end = self.hole
        return (
            message.symbol == SYMBOL
            and message.expiry == CONTRACT_EXPIRY
            and message.start < start
            and message.end >= end
        )

    def _in_hole(self, ts: int) -> bool:
        if self.hole is None:
            return False
        return self.hole[0] <= ts < self.hole[1]


def make_market(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "config/market/calendar_groups.toml", path / "calendar_groups.toml")
    (path / "holidays").mkdir()
    for source in (ROOT / "config/market/holidays").glob("*.toml"):
        shutil.copy2(source, path / "holidays" / source.name)
    (path / "instruments.toml").write_text(INSTRUMENTS, encoding="utf-8")
    return path


def contract_for(reference: ReferenceData, expiry: str) -> Contract:
    instrument = reference.registry.get(SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    year = int(expiry[:4])
    return next(
        item for item in generate_contracts(instrument, calendar, year, year) if item.expiry == expiry
    )


def trading_days(reference: ReferenceData, first: date, last: date) -> list[date]:
    instrument = reference.registry.get(SYMBOL)
    schedule = reference.calendar_groups[instrument.calendar_group]
    holidays = reference.holidays[instrument.calendar_group]
    days = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
    return [
        day
        for day in days
        if expected_minutes(day, schedule) and holidays.day_kind(day) is not CalendarStatus.HOLIDAY_CLOSED
    ]


def session_bounds(reference: ReferenceData, day: date) -> tuple[int, int]:
    instrument = reference.registry.get(SYMBOL)
    ranges = expected_minutes(day, reference.calendar_groups[instrument.calendar_group])
    return to_ns(ranges[0].start), to_ns(ranges[-1].end)


def make_bar(day: date, reference: ReferenceData, minute: int) -> BarMessage:
    start, _ = session_bounds(reference, day)
    return BarMessage(
        schema_version=BAR_SCHEMA_VERSION,
        symbol=SYMBOL,
        expiry=CONTRACT_EXPIRY,
        ts=start + minute * BARS_PER_SESSION_MINUTE,
        open=1_000_000,
        high=1_000_025,
        low=999_975,
        close=1_000_000,
        volume=100,
        source=BAR_HISTORY,
    )


def make_history(reference: ReferenceData) -> tuple[tuple[BarMessage, ...], list[date], date, date]:
    contract = contract_for(reference, CONTRACT_EXPIRY)
    expiry_day = contract.last_minute.date()
    may_days = trading_days(reference, date(2026, 5, 1), date(2026, 5, 31))
    june_days = trading_days(reference, date(2026, 6, 1), expiry_day)
    hole_day = june_days[1]
    data_days = [may_days[0], may_days[1], june_days[0], hole_day, june_days[2], expiry_day]
    bars: list[BarMessage] = []
    for day in data_days:
        bars.extend(make_bar(day, reference, minute) for minute in range(BARS_PER_DATA_DAY))
    bars.extend(make_bar(HOLIDAY, reference, minute) for minute in range(GOOD_FRIDAY_BARS))
    late = make_bar(expiry_day, reference, 0)
    late = msgspec.structs.replace(late, ts=to_ns(contract.last_minute) + NS_PER_MINUTE)
    bars.append(late)
    return tuple(bars), data_days, hole_day, expiry_day


@contextmanager
def open_session(data_dir: Path, reference: ReferenceData, now: datetime | None = None) -> Iterator[Session]:
    moment = now or NOW
    config = StorageConfig(
        data_dir=data_dir,
        keep_generations=3,
        manifest_retries=2,
        manifest_retry_delay=0.0,
        staged_batch_timeout_seconds=300.0,
    )
    store = BarStore(config)
    store.start()
    writer = BatchWriter(store, reference, clock=lambda: moment)
    writer.start()
    handlers = BusHandlers(writer, StatusReader(store, reference))
    session = Session(config, store, writer, handlers, InMemoryBus(handlers))
    try:
        yield session
    finally:
        writer.stop()
        store.close()


async def run_load(
    reference: ReferenceData,
    market_dir: Path,
    bus: InMemoryBus,
    bridge: ControlledBridge,
) -> bool:
    port = await bridge.start()
    config = ClientConfig(
        token="test-token",
        port=port,
        market_dir=market_dir,
        connect_timeout=0.5,
        history_timeout=2.0,
        reconnect_base_delay=0.01,
    )
    client = BridgeClient(config)
    await client.connect()
    try:
        retry = RetryConfig(first_wait=0.001, factor=2.0, tries=TRIES)

        def now_ns() -> int:
            return NOW_NS

        async def no_sleep(seconds: float) -> None:
            return None

        store_client = StoreClient(bus, reference.registry)
        windows = ContractWindow(reference)
        observer = FetchObserver(DayFetcher(client, now_ns, no_sleep, retry))
        alerts = AlertPublisher(bus)
        backfill = DayBackfill(observer, store_client, alerts, windows, now_ns)
        planner = LoadPlanner(store_client, windows, FLOOR, now_ns, 1)
        watch = BridgeWatch(observer, AlertReporter(alerts, now_ns), BRIDGE_FAILURE_LIMIT)
        return await InitialLoad(planner, backfill, observer, watch).run()
    finally:
        await client.close()
        await bridge.stop()


def read_table(data_dir: Path, table: TableName) -> list[dict[str, object]]:
    manifest = current_files(data_dir)
    assert manifest is not None
    schema = TABLE_SCHEMAS[table]
    rows: list[dict[str, object]] = []
    for path in manifest.tables[table]:
        values = pq.ParquetFile(data_dir / path).read().cast(schema)
        rows.extend(values.to_pylist())
    return rows


def status_days(session: Session, reference: ReferenceData, first: date, last: date) -> dict[str, object]:
    request = StatusReport(
        SCHEMA_VERSION,
        ContractKey(SYMBOL, CONTRACT_EXPIRY),
        first.isoformat(),
        last.isoformat(),
        NOW_NS,
    )
    payload = session.handlers.status(encode_message(request, reference.registry))
    reply = decode_message(payload, reference.registry)
    assert isinstance(reply, StatusReportResult)
    return {day.trade_date: day for day in reply.days}


def history_requests(bridge: ControlledBridge) -> list[HistoryRequest]:
    return [item for item in bridge.received if isinstance(item, HistoryRequest)]


def _run_first_phase(
    data_dir: Path, reference: ReferenceData, market_dir: Path, bars: tuple[BarMessage, ...]
) -> tuple[list[HistoryRequest], list[dict[str, object]]]:
    with open_session(data_dir, reference) as first:
        bridge = ControlledBridge(
            FakeConfig(history={(SYMBOL, CONTRACT_EXPIRY): bars}, registry=reference.registry),
            fail_after=FIRST_RUN_ANSWERED,
        )
        completed = asyncio.run(run_load(reference, market_dir, first.bus, bridge))
        alerts = [decode_alert(payload).kind for _, payload in first.bus.published]
        requests = history_requests(bridge)
        assert completed is False
        assert AlertKind.BRIDGE_UNREACHABLE in alerts
        assert len(requests) == FIRST_RUN_ANSWERED + TRIES * BRIDGE_FAILURE_LIMIT
        assert {request.expiry for request in requests[:FIRST_RUN_ANSWERED]} == {FUTURE_EXPIRY}
        assert read_table(data_dir, TableName.BARS) == []
        marks = read_table(data_dir, TableName.FINAL_MARKS)
        assert marks and {row["expiry"] for row in marks} == {FUTURE_EXPIRY}
        return requests, marks


def _run_restart_phase(
    data_dir: Path,
    reference: ReferenceData,
    market_dir: Path,
    bars: tuple[BarMessage, ...],
    hole_bounds: tuple[int, int],
) -> list[HistoryRequest]:
    with open_session(data_dir, reference) as restarted:
        bridge = ControlledBridge(
            FakeConfig(history={(SYMBOL, CONTRACT_EXPIRY): bars}, registry=reference.registry),
            hole=hole_bounds,
        )
        completed = asyncio.run(run_load(reference, market_dir, restarted.bus, bridge))
        requests = history_requests(bridge)
        assert completed is True
        assert restarted.bus.published == []
        assert {request.expiry for request in requests}.isdisjoint({FUTURE_EXPIRY})
        assert not any(
            request.expiry == CONTRACT_EXPIRY
            and request.start == hole_bounds[0]
            and request.end == hole_bounds[1]
            for request in requests
        )
        assert {request.expiry for request in requests} <= {
            "2026-09",
            CONTRACT_EXPIRY,
            OLDER_EXPIRY,
            "2027-03",
            "2027-06",
            "2027-09",
            *OLDER_EMPTY_EXPIRIES,
        }
        _assert_store_files(restarted, reference, data_dir, bars, hole_bounds)
        return requests


def _run_recovery_phase(
    data_dir: Path,
    reference: ReferenceData,
    market_dir: Path,
    bars: tuple[BarMessage, ...],
    hole: tuple[int, int],
) -> None:
    with open_session(data_dir, reference) as recovered:
        bridge = ControlledBridge(
            FakeConfig(history={(SYMBOL, CONTRACT_EXPIRY): bars}, registry=reference.registry)
        )
        assert asyncio.run(run_load(reference, market_dir, recovered.bus, bridge)) is True
        assert any(
            item.expiry == CONTRACT_EXPIRY and (item.start, item.end) == hole
            for item in history_requests(bridge)
        )
        stored = [item for item in read_table(data_dir, TableName.BARS) if item["expiry"] == CONTRACT_EXPIRY]
        recovered_bars = [item for item in stored if hole[0] <= to_ns(item["ts"]) < hole[1]]
        assert len(recovered_bars) == BARS_PER_DATA_DAY


def _assert_store_files(
    session: Session,
    reference: ReferenceData,
    data_dir: Path,
    bars: tuple[BarMessage, ...],
    hole_bounds: tuple[int, int],
) -> None:
    contract = contract_for(reference, CONTRACT_EXPIRY)
    _bars, data_days, hole_day, expiry_day = make_history(reference)
    manifest = current_files(data_dir)
    assert manifest is not None
    assert any(path.startswith("symbol=MNQ/year=2026/bars-") for path in manifest.tables[TableName.BARS])
    stored_bars = [row for row in read_table(data_dir, TableName.BARS) if row["expiry"] == CONTRACT_EXPIRY]
    expected_bars = [
        item
        for item in bars
        if item.ts <= to_ns(contract.last_minute) and not hole_bounds[0] <= item.ts < hole_bounds[1]
    ]
    assert len(stored_bars) == len(expected_bars)
    assert max(row["ts"] for row in stored_bars) <= contract.last_minute
    stored_days = {row["trade_date"] for row in stored_bars}
    assert stored_days == (set(data_days) - {hole_day}) | {HOLIDAY}
    assert hole_day not in stored_days and expiry_day in stored_days and HOLIDAY in stored_days
    marks = read_table(data_dir, TableName.FINAL_MARKS)
    _assert_marks(marks, data_days, expiry_day)
    _assert_statuses(session, reference, hole_day, expiry_day)


def _assert_marks(marks: list[dict[str, object]], data_days: list[date], expiry_day: date) -> None:
    expiries = {row["expiry"] for row in marks}
    assert expiries <= {
        FUTURE_EXPIRY,
        "2026-09",
        CONTRACT_EXPIRY,
        OLDER_EXPIRY,
        "2027-03",
        "2027-06",
        "2027-09",
        *OLDER_EMPTY_EXPIRIES,
    }
    assert FUTURE_EXPIRY in expiries and "2025-03" not in expiries
    june_marks = {row["trade_date"] for row in marks if row["expiry"] == CONTRACT_EXPIRY}
    assert set(data_days) <= june_marks
    assert expiry_day in june_marks and EMPTY_DAY in june_marks and HOLIDAY in june_marks
    assert date(2026, 2, 2) in june_marks and date(2026, 1, 5) in june_marks
    assert not any(row["trade_date"].year < FLOOR[SYMBOL].year for row in marks)
    assert not any(row["expiry"] == CONTRACT_EXPIRY and row["trade_date"] < CONTRACT_STOP for row in marks)
    assert any(row["expiry"] == OLDER_EXPIRY for row in marks)
    assert not any(row["expiry"] == OLDER_EXPIRY and row["trade_date"] < OLDER_STOP for row in marks)
    assert expiries >= OLDER_EMPTY_EXPIRIES


def _assert_statuses(session: Session, reference: ReferenceData, hole_day: date, expiry_day: date) -> None:
    april = status_days(session, reference, date(2026, 4, 1), date(2026, 4, 30))
    holiday = april[HOLIDAY.isoformat()]
    assert holiday.status is DayStatus.FINAL and holiday.final is True
    assert holiday.kind.value == "irregular" and holiday.reason == "early_close"
    assert all(group.status.value != "missing" for group in holiday.minutes)
    assert april[EMPTY_DAY.isoformat()].status is DayStatus.FINAL_NO_DATA
    assert april[EMPTY_DAY.isoformat()].final is True
    june = status_days(session, reference, date(2026, 6, 1), expiry_day)
    assert june[hole_day.isoformat()].status.value.startswith("final")
    assert june[expiry_day.isoformat()].status.value.startswith("final")


def test_load_against_real_store_handles_empty_months_expiry_hole_holiday_and_restart(
    tmp_path: Path,
) -> None:
    market_dir = make_market(tmp_path / "market")
    reference = load_reference(market_dir)
    bars, _data_days, hole_day, _expiry_day = make_history(reference)
    hole_bounds = session_bounds(reference, hole_day)
    data_dir = tmp_path / "data"

    first_requests, _first_marks = _run_first_phase(data_dir, reference, market_dir, bars)
    assert first_requests
    _run_restart_phase(data_dir, reference, market_dir, bars, hole_bounds)
    _run_recovery_phase(data_dir, reference, market_dir, bars, hole_bounds)
