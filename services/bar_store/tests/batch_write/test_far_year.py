from __future__ import annotations

from datetime import date, timedelta

from bar_store.batch_write import BatchWriter
from bar_store.bus import BusHandlers
from bar_store.config import StorageConfig
from bar_store.storage import BarStore
from contracts.bar_files import TableName
from domain.calendar import expected_minutes
from support import (
    FIXED_NOW,
    TEST_EXPIRY,
    TEST_SYMBOL,
    FakeBus,
    ServiceBundle,
    bar,
    encode,
    fetch,
    result_from,
    table_rows,
    to_ns,
    write_message,
)

DAY = date(2024, 6, 3)
BARS = 3


def _bars(schedule: object, price: int) -> list[object]:
    values = []
    for minute_range in expected_minutes(DAY, schedule):
        current = minute_range.start
        while current < minute_range.end and len(values) < BARS:
            values.append(bar(to_ns(current), price=price))
            current += timedelta(minutes=1)
    return values


def _send(bus: FakeBus, bars: list[object]) -> object:
    record = fetch(bars[0].ts, bars[-1].ts + 60_000_000_000)
    message = write_message(bars, symbol=TEST_SYMBOL, expiry=TEST_EXPIRY, record=record)
    return result_from(bus.request("bar_store.write", encode(message)))


def test_stored_bar_two_years_before_expiry_is_visible(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    first = _bars(schedule, 1_000_000)
    assert _send(service.bus, first).inserted == BARS
    assert _send(service.bus, first).unchanged == BARS
    changed = _bars(schedule, 1_100_000)
    assert _send(service.bus, changed).corrected == BARS
    assert len(table_rows(config.data_dir, TableName.CORRECTIONS)) == BARS

    service.writer.stop()
    service.store.close()
    store = BarStore(config)
    store.start()
    writer = BatchWriter(store, service.writer.reference, clock=lambda: FIXED_NOW)
    writer.start()
    bus = FakeBus(BusHandlers(writer, service.handlers.reader))
    try:
        assert _send(bus, changed).unchanged == BARS
        second = _bars(schedule, 1_200_000)
        assert _send(bus, second).corrected == BARS
        assert len(table_rows(config.data_dir, TableName.CORRECTIONS)) == BARS * 2
    finally:
        writer.stop()
        store.close()
