from __future__ import annotations

import gc
from datetime import date, timedelta

import pyarrow.parquet as pq
from bar_store.config import StorageConfig
from contracts.bar_files import TableName, current_files
from domain.calendar import expected_minutes
from support import BENCH_SYMBOL, ServiceBundle, bar, encode, fetch, to_ns, write_message

EXPIRIES = (
    *(f"2025-{month:02d}" for month in range(9, 13)),
    "2026-01",
    "2026-02",
    "2026-03",
    "2026-04",
)
FIRST = EXPIRIES[:4]
REST = EXPIRIES[4:]
BARS_PER_DAY = 20
DICT_LIMIT = BARS_PER_DAY * 2


def _day(expiry: str) -> date:
    year, month = int(expiry[:4]), int(expiry[5:7])
    return date(year - 1, 12, 15) if month == 1 else date(year, month - 1, 15)


def _write(service: ServiceBundle, expiry: str) -> int:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    day = _day(expiry)
    while not expected_minutes(day, schedule):
        day += timedelta(days=1)
    bars = []
    for minute_range in expected_minutes(day, schedule):
        current = minute_range.start
        while current < minute_range.end and len(bars) < BARS_PER_DAY:
            bars.append(bar(to_ns(current), symbol=BENCH_SYMBOL, expiry=expiry))
            current += timedelta(minutes=1)
    record = fetch(bars[0].ts, bars[-1].ts + 60_000_000_000)
    service.bus.request(
        "bar_store.write",
        encode(write_message(bars, symbol=BENCH_SYMBOL, expiry=expiry, record=record)),
    )
    return len(bars)


def _held_dicts(state: object) -> int:
    """Count dictionaries reachable from the writer's state, without allocator noise."""
    seen: set[int] = set()
    todo = [state]
    count = 0
    while todo:
        item = todo.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, dict):
            count += 1
            todo.extend(item.keys())
            todo.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            todo.extend(item)
        elif type(item).__module__.startswith(("bar_store", "contracts.bar_files")):
            todo.extend(gc.get_referents(item))
    return count


def test_state_does_not_grow_with_the_number_of_contracts(
    config: StorageConfig, service: ServiceBundle
) -> None:
    """A writer that keeps a row dictionary per stored bar fails this test."""
    for expiry in FIRST:
        _write(service, expiry)
    gc.collect()
    after_four = _held_dicts(service.writer.state)
    for expiry in REST:
        _write(service, expiry)
    gc.collect()
    after_eight = _held_dicts(service.writer.state)

    assert after_eight - after_four <= DICT_LIMIT
    manifest = current_files(config.data_dir)
    assert manifest is not None
    stored = sum(
        pq.ParquetFile(config.data_dir / path).metadata.num_rows for path in manifest.tables[TableName.BARS]
    )
    assert stored == BARS_PER_DAY * len(EXPIRIES)
