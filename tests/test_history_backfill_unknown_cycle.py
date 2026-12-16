from __future__ import annotations

import asyncio
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from bridge_client import BridgeClient, ClientConfig, FakeBridge, FakeConfig
from contracts.alerts import AlertKind, decode_alert
from contracts.bar_files import TableName
from contracts.bars import BAR_HISTORY, BarMessage
from contracts.bars import SCHEMA_VERSION as BAR_SCHEMA_VERSION
from contracts.bridge import HistoryRequest
from contracts.reference import ReferenceData, load_reference
from domain.bars import to_ns
from domain.calendar import expected_minutes
from domain.expiry import Contract, ExpiryCalendar, generate_contracts, shift_month
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from history_backfill.windows import ContractWindow
from test_history_backfill_real_store import InMemoryBus, open_session, read_table

ROOT = Path(__file__).resolve().parents[1]
SYMBOL = "MGC"
NOW = datetime(2026, 10, 15, 12, tzinfo=UTC)
FLOOR = {SYMBOL: date(2024, 1, 1)}
DATA_EXPIRIES = ("2026-08", "2025-12", "2025-08")
UNKNOWN_FORWARD = "2027-02"
STOP_EXPIRIES = ("2025-06", "2025-04", "2025-02", "2024-12", "2024-10", "2024-08")
TRIES = 3
BRIDGE_FAILURE_LIMIT = 3
INSTRUMENTS = """schema_version = 1

[[instruments]]
symbol = "MGC"
tick_size = "0.10"
point_value = "10"
calendar_group = "metals"
listed_months = [2, 4, 6, 8, 10, 12]
expiry_rule = "third_last_business_day"
expiry_time = "17:00"
expiry_time_checked = true

[instruments.checks]
outlier_multiple = 10
outlier_window = 60
volume_spike_multiple = 10
volume_spike_days = 20
stale_minutes = 5
final_day_change_limit = "0.05"
"""


class UnknownOctoberBridge(FakeBridge):
    def _unknown(self, expiry: str) -> bool:
        return expiry.endswith("-10") or expiry == UNKNOWN_FORWARD


def _market(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "config/market/calendar_groups.toml", path / "calendar_groups.toml")
    (path / "holidays").mkdir()
    for source in (ROOT / "config/market/holidays").glob("*.toml"):
        shutil.copy2(source, path / "holidays" / source.name)
    (path / "instruments.toml").write_text(INSTRUMENTS, encoding="utf-8")
    return path


def _contract(reference: ReferenceData, expiry: str) -> Contract:
    instrument = reference.registry.get(SYMBOL)
    calendar = ExpiryCalendar(
        reference.calendar_groups[instrument.calendar_group],
        reference.holidays[instrument.calendar_group],
    )
    year = int(expiry[:4])
    return next(
        item for item in generate_contracts(instrument, calendar, year, year) if item.expiry == expiry
    )


def _session_day(reference: ReferenceData, contract: Contract) -> date:
    schedule = reference.calendar_groups[reference.registry.get(SYMBOL).calendar_group]
    year, month = shift_month(int(contract.expiry[:4]), int(contract.expiry[5:7]), -1)
    day = date(year, month, 1)
    while not expected_minutes(day, schedule):
        day += timedelta(days=1)
    return day


def _history(reference: ReferenceData) -> dict[tuple[str, str], tuple[BarMessage, ...]]:
    history = {}
    for expiry in DATA_EXPIRIES:
        contract = _contract(reference, expiry)
        day = _session_day(reference, contract)
        schedule = reference.calendar_groups[reference.registry.get(SYMBOL).calendar_group]
        start = expected_minutes(day, schedule)[0].start
        ts = to_ns(start)
        history[(SYMBOL, expiry)] = tuple(
            BarMessage(
                BAR_SCHEMA_VERSION,
                SYMBOL,
                expiry,
                ts + index * 60_000_000_000,
                10000,
                10010,
                9990,
                10000,
                100,
                BAR_HISTORY,
            )
            for index in range(2)
        )
    return history


async def _run_load(
    reference: ReferenceData,
    market_dir: Path,
    bus: InMemoryBus,
    bridge: UnknownOctoberBridge,
) -> bool:
    port = await bridge.start()
    client = BridgeClient(
        ClientConfig(
            token="test-token",
            port=port,
            market_dir=market_dir,
            connect_timeout=0.5,
            history_timeout=2.0,
            reconnect_base_delay=0.01,
        )
    )
    await client.connect()
    try:
        retry = RetryConfig(first_wait=0.001, factor=2.0, tries=TRIES)

        def clock() -> int:
            return to_ns(NOW)

        async def no_sleep(seconds: float) -> None:
            return None

        store_client = StoreClient(bus, reference.registry)
        windows = ContractWindow(reference)
        observer = FetchObserver(DayFetcher(client, clock, no_sleep, retry), retry.tries)
        alerts = AlertPublisher(bus)
        backfill = DayBackfill(observer, store_client, alerts, windows, clock)
        planner = LoadPlanner(store_client, windows, FLOOR, clock, 1)
        watch = BridgeWatch(observer, AlertReporter(alerts, clock), BRIDGE_FAILURE_LIMIT)
        return await InitialLoad(planner, backfill, observer, watch).run()
    finally:
        await client.close()
        await bridge.stop()


def test_unknown_month_in_each_cycle_does_not_hide_older_contracts(tmp_path: Path) -> None:
    market_dir = _market(tmp_path / "market")
    reference = load_reference(market_dir)
    data_dir = tmp_path / "data"
    with open_session(data_dir, reference, now=NOW) as session:
        bridge = UnknownOctoberBridge(
            FakeConfig(history=_history(reference), registry=reference.registry, echo_heartbeat=True)
        )
        completed = asyncio.run(_run_load(reference, market_dir, session.bus, bridge))
        requests = [item for item in bridge.received if isinstance(item, HistoryRequest)]
        requested = {item.expiry for item in requests}
        stored = {row["expiry"] for row in read_table(data_dir, TableName.BARS)}
        alerts = [decode_alert(payload) for _, payload in session.bus.published]

        assert completed is True
        assert set(DATA_EXPIRIES) <= stored
        assert {"2026-10", "2025-10"} <= requested
        assert set(STOP_EXPIRIES) <= requested
        assert "2024-06" not in requested
        assert "2026-12" in requested and UNKNOWN_FORWARD in requested
        assert "2027-04" in requested and "2027-12" not in requested
        assert any(
            alert.kind is AlertKind.DAY_NOT_FINAL
            and alert.contract is not None
            and alert.contract.expiry == "2026-10"
            for alert in alerts
        )
