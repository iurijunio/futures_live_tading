from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from bar_store.batch_write import BatchWriter
from bar_store.bus import BusHandlers
from bar_store.config import StorageConfig
from bar_store.status_report import StatusReader
from bar_store.storage import BarStore
from contracts.reference import ReferenceData, load_reference
from support import (
    FIXED_NOW,
    FRESH_SYMBOL,
    TEST_SYMBOL,
    FakeBus,
    ServiceBundle,
    make_market,
)

GROUPS = """
schema_version = 1

[[calendar_groups]]
name = "equity_index"
timezone = "UTC"
open_weekdays = [6, 0, 1, 2, 3]
close_weekdays = [0, 1, 2, 3, 4]
open_time = "23:00"
close_time = "01:00"
break_start = "23:30"
break_end = "23:45"
market_wide_gap_minutes = 15
"""


@pytest.fixture
def pair_reference(tmp_path: Path) -> ReferenceData:
    return load_reference(_pair_market(tmp_path / "pair_market"))


@pytest.fixture
def pair_service(pair_reference: ReferenceData, tmp_path: Path) -> Iterator[ServiceBundle]:
    config = StorageConfig(
        data_dir=tmp_path / "pair_data",
        keep_generations=3,
        manifest_retries=2,
        manifest_retry_delay=0.0,
    )
    store = BarStore(config)
    store.start()
    writer = BatchWriter(store, pair_reference, clock=lambda: FIXED_NOW)
    writer.start()
    handlers = BusHandlers(writer, StatusReader(store, pair_reference))
    bundle = ServiceBundle(store=store, writer=writer, handlers=handlers, bus=FakeBus(handlers))
    try:
        yield bundle
    finally:
        writer.stop()
        store.close()


def _pair_market(path: Path) -> Path:
    market = make_market(path)
    for holiday in (market / "holidays").glob("*.toml"):
        if holiday.name != "equity_index.toml":
            holiday.unlink()
    (market / "calendar_groups.toml").write_text(GROUPS, encoding="utf-8")
    (market / "instruments.toml").write_text(_instruments(), encoding="utf-8")
    return market


def _instruments() -> str:
    rows = [
        _instrument(TEST_SYMBOL, True),
        _instrument(FRESH_SYMBOL, False),
    ]
    return "schema_version = 1\n" + "\n".join(rows)


def _instrument(symbol: str, verified: bool) -> str:
    checked = "true" if verified else "false"
    return f"""
[[instruments]]
symbol = "{symbol}"
tick_size = "0.25"
point_value = "2"
calendar_group = "equity_index"
listed_months = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
expiry_rule = "third_friday"
expiry_time = "00:30"
expiry_time_checked = {checked}

[instruments.checks]
outlier_multiple = 10
outlier_window = 60
volume_spike_multiple = 10
volume_spike_days = 20
stale_minutes = 5
final_day_change_limit = "0.05"
"""
