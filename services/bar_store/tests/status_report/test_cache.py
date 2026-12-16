from __future__ import annotations

from array import array
from dataclasses import replace
from datetime import UTC, date, datetime
from time import monotonic, sleep

import pytest
from bar_store.batch_write import BatchWriter
from bar_store.bus import BusHandlers
from bar_store.status_report import StatusReader, reading
from bar_store.status_report.reading import ManifestReader, StatusCache
from bar_store.storage import BarStore
from contracts.bar_store import SCHEMA_VERSION, ContractKey, StatusReport
from contracts.subjects import BAR_STORE_WRITE
from domain.bars import to_ns
from domain.calendar import MinuteRange
from support import (
    FIXED_NOW,
    TEST_SYMBOL,
    FakeBus,
    ServiceBundle,
    encode,
    report_from,
    session_bars,
    write_message,
)

DAY = date(2026, 4, 6)
BEFORE_DAY = date(2025, 12, 15)
FIRST_YEAR = date(2025, 1, 1)
LAST_YEAR = date(2026, 12, 31)
LATER_DAY = date(2027, 4, 5)
EXPIRY = "2026-04"
LATER_EXPIRY = "2027-04"
AS_OF = to_ns(datetime(2026, 4, 20, 12, tzinfo=UTC))


def _range_payload(bus: FakeBus, expiry: str, first: date, last: date) -> bytes:
    message = StatusReport(
        SCHEMA_VERSION, ContractKey(TEST_SYMBOL, expiry), first.isoformat(), last.isoformat(), AS_OF
    )
    return bus.request("bar_store.status", encode(message))


def _status_payload(bus: FakeBus, expiry: str, day: date) -> bytes:
    message = StatusReport(
        SCHEMA_VERSION,
        ContractKey(TEST_SYMBOL, expiry),
        day.isoformat(),
        day.isoformat(),
        AS_OF,
    )
    return bus.request("bar_store.status", encode(message))


def _status(service: ServiceBundle, expiry: str, day: date) -> object:
    return report_from(_status_payload(service.bus, expiry, day))


def _write(service: ServiceBundle, expiry: str, day: date) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(day, schedule, expiry=expiry, count=2)
    payload = encode(write_message(bars, expiry=expiry))
    service.bus.request(BAR_STORE_WRITE, payload)


def test_cache_keeps_other_years_across_a_commit(
    service: ServiceBundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(service, EXPIRY, DAY)
    calls = 0
    original = reading._read_bar_file

    def counted(connection: object, path: object) -> object:
        nonlocal calls
        calls += 1
        return original(connection, path)

    monkeypatch.setattr(reading, "_read_bar_file", counted)
    first = _status(service, EXPIRY, DAY)
    assert first.days
    first_calls = calls
    assert first_calls >= 1

    _write(service, LATER_EXPIRY, LATER_DAY)
    second = _status(service, EXPIRY, DAY)

    assert second.days == first.days
    assert calls == first_calls  # the 2026 contract stayed in cache after the 2027 commit


def test_cache_holds_compact_runs(service: ServiceBundle) -> None:
    _write(service, EXPIRY, DAY)
    assert _status(service, EXPIRY, DAY).days
    cache = service.handlers.reader.cache

    assert cache._bars
    for files in cache._bars.values():
        for days in files.values():
            for runs in days.values():
                assert isinstance(runs[0], array) and isinstance(runs[1], array)
    for rows in cache._tables.values():
        assert not any(isinstance(value, MinuteRange) for column in rows.columns.values() for value in column)


def test_idle_release_empties_the_cache_and_the_next_reply_matches(config: object, reference: object) -> None:
    config = replace(config, status_cache_idle_seconds=60.0)  # type: ignore[arg-type]
    store = BarStore(config)
    store.start()
    writer = BatchWriter(store, reference, clock=lambda: FIXED_NOW)  # type: ignore[arg-type]
    reader = StatusReader(store, reference)  # type: ignore[arg-type]
    bus = FakeBus(BusHandlers(writer, reader))  # type: ignore[arg-type]
    writer.start()
    try:
        schedule = reference.calendar_groups["equity_index"]  # type: ignore[attr-defined]
        bars = session_bars(DAY, schedule, count=2)
        bus.request(BAR_STORE_WRITE, encode(write_message(bars)))
        first = _status_payload(bus, EXPIRY, DAY)
        assert reader.cache._bars and reader.cache._tables

        if reader.cache._timer is not None:
            reader.cache._timer.cancel()
        reader.cache._last_use = monotonic() - 60  # the idle time has passed
        reader.cache._expire()
        assert not reader.cache._bars and not reader.cache._tables  # released without a new query
        assert _status_payload(bus, EXPIRY, DAY) == first
    finally:
        writer.stop()
        store.close()


def test_commit_to_one_year_file_does_not_leave_stale_runs(service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    _write(service, EXPIRY, BEFORE_DAY)
    _write(service, EXPIRY, DAY)
    cached_before = _range_payload(service.bus, EXPIRY, FIRST_YEAR, LAST_YEAR)
    cache = service.handlers.reader.cache
    assert any("year=2025" in path for path in cache._bars)
    assert any("year=2026" in path for path in cache._bars)

    fresh_reader = StatusReader(service.store, service.writer.reference)
    fresh_handlers = BusHandlers(service.writer, fresh_reader)
    message = StatusReport(
        SCHEMA_VERSION, ContractKey(TEST_SYMBOL, EXPIRY), FIRST_YEAR.isoformat(), LAST_YEAR.isoformat(), AS_OF
    )
    assert cached_before == fresh_handlers.status(encode(message))

    changed = session_bars(DAY, schedule, expiry=EXPIRY, count=3, price=1_100_000)
    service.bus.request(BAR_STORE_WRITE, encode(write_message(changed, expiry=EXPIRY)))
    cached_after = _range_payload(service.bus, EXPIRY, FIRST_YEAR, LAST_YEAR)
    fresh_after = StatusReader(service.store, service.writer.reference)
    fresh_handlers = BusHandlers(service.writer, fresh_after)
    assert cached_after == fresh_handlers.status(encode(message))

    pair = (TEST_SYMBOL, EXPIRY)
    with ManifestReader(service.store.config.data_dir, service.store.current(), cache) as reader:
        cached_data = reader.load([pair], (TEST_SYMBOL,), FIRST_YEAR, LAST_YEAR)
    with ManifestReader(service.store.config.data_dir, service.store.current(), fresh_after.cache) as reader:
        fresh_data = reader.load([pair], (TEST_SYMBOL,), FIRST_YEAR, LAST_YEAR)
    assert cached_data.counts == fresh_data.counts
    assert cached_data.bars == fresh_data.bars

    def runs(state: StatusCache) -> list[object]:
        return [item for files in state._bars.values() for days in files.values() for item in days.values()]

    assert len(runs(cache)) == len(runs(fresh_after.cache))
    assert sum(item[2] for item in runs(cache)) == sum(item[2] for item in runs(fresh_after.cache))


def test_timer_with_an_active_query_keeps_the_cache() -> None:
    cache = StatusCache(0.01)
    cache.begin()
    cache._bars["busy"] = {}
    cache._last_use = monotonic() - 1

    cache._expire()  # the timer fires while the query is still active

    assert cache._bars
    assert cache._timer is not None
    cache.end()
    deadline = monotonic() + 2.0
    while cache._bars and monotonic() < deadline:
        sleep(0.005)
    assert not cache._bars  # the real timer fired by itself
    assert cache._timer is None
