from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from bar_store.config import StorageConfig
from contracts.bar_files import TableName
from contracts.bar_store import StoreErrorCode
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.batch_checks.models import NS_PER_MINUTE
from support import (
    FIXED_NOW,
    FRESH_SYMBOL,
    ServiceBundle,
    bar,
    encode,
    error_from,
    final_message,
    mark_result_from,
    result_from,
    session_bars,
    storage_snapshot,
    table_rows,
    to_ns,
    write_message,
)

DAY = datetime(2026, 4, 8, tzinfo=UTC).date()
AFTER_CLOSE = to_ns(datetime(2026, 4, 8, 22, tzinfo=UTC))
BEFORE_CLOSE = to_ns(datetime(2026, 4, 8, 20, tzinfo=UTC))
PRICE = 1_000_000
GUARDED_BARS = 20
CHANGED_BARS = 2
GAP_BARS = 3


def _bars(service: ServiceBundle, count: int) -> tuple[object, ...]:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    return session_bars(DAY, schedule, count=count)


def _encode_mark(message: object) -> bytes:
    return encode(message)


def test_final_guard_refuses_more_than_five_percent_then_forces_and_logs(
    config: StorageConfig, service: ServiceBundle, capsys: pytest.CaptureFixture[str]
) -> None:
    bars = _bars(service, GUARDED_BARS)

    def send(values: object) -> bytes:
        return service.bus.request("bar_store.write", encode(write_message(values)))

    send(bars)
    mark = final_message(DAY, fetched_at=AFTER_CLOSE, start=bar_datetime(bars[0].ts))
    marked = mark_result_from(service.bus.request("bar_store.mark_final", _encode_mark(mark)))
    assert marked.status is DayStatus.FINAL
    before = storage_snapshot(config.data_dir)

    changed = [bar(bars[index].ts, price=PRICE + 25) for index in (0, 1)]
    error = error_from(send(changed))

    assert error.code is StoreErrorCode.FINAL_DAY_GUARD
    assert storage_snapshot(config.data_dir) == before
    assert "final_day_guard" in capsys.readouterr().out

    forced = result_from(send_with_force(service, changed))

    assert forced.forced is True
    assert forced.corrected == CHANGED_BARS
    logs = table_rows(config.data_dir, TableName.LOAD_LOG)
    assert logs[-1]["forced"] is True
    mark = table_rows(config.data_dir, TableName.FINAL_MARKS)[0]
    assert mark["changed_at"] is not None


def test_gap_fill_on_a_final_day_is_applied_and_reopens_the_day(
    config: StorageConfig, service: ServiceBundle
) -> None:
    bars = _bars(service, GAP_BARS)
    service.bus.request("bar_store.write", encode(write_message(bars)))
    mark = final_message(
        DAY,
        fetched_at=AFTER_CLOSE,
        start=bar_datetime(bars[0].ts),
        end=bar_datetime(bars[-1].ts) + timedelta(minutes=1),
    )
    status = mark_result_from(service.bus.request("bar_store.mark_final", _encode_mark(mark)))

    assert status.status is DayStatus.FINAL_WITH_GAPS
    gaps = table_rows(config.data_dir, TableName.KNOWN_GAPS)
    assert gaps and all(row["filled_at"] is None for row in gaps)
    original_start = gaps[0]["start"]

    inserted = bar(bars[-1].ts + NS_PER_MINUTE)
    result = result_from(service.bus.request("bar_store.write", encode(write_message([inserted]))))

    assert result.inserted == 1
    gaps = table_rows(config.data_dir, TableName.KNOWN_GAPS)
    assert all(row["start"] > original_start for row in gaps)
    stored_mark = table_rows(config.data_dir, TableName.FINAL_MARKS)[0]
    assert stored_mark["changed_at"] == to_ns(FIXED_NOW)

    later = FIXED_NOW + timedelta(minutes=1)
    service.writer.clock = lambda: later
    second = bar(inserted.ts + NS_PER_MINUTE)
    result = result_from(service.bus.request("bar_store.write", encode(write_message([second]))))

    assert result.inserted == 1
    stored_mark = table_rows(config.data_dir, TableName.FINAL_MARKS)[0]
    assert stored_mark["changed_at"] == to_ns(later)


def test_final_mark_before_the_close_is_rejected(service: ServiceBundle) -> None:
    message = final_message(DAY, fetched_at=BEFORE_CLOSE)

    error = error_from(service.bus.request("bar_store.mark_final", _encode_mark(message)))

    assert error.code is StoreErrorCode.FINAL_BEFORE_CLOSE
    assert "before" in error.detail
    assert table_rows(service.store.config.data_dir, TableName.FINAL_MARKS) == []


def send_with_force(service: ServiceBundle, values: object) -> bytes:
    return service.bus.request("bar_store.write", encode(write_message(values, force=True)))


def test_a_symbol_added_only_to_the_registry_is_stored(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(DAY, schedule, count=1, symbol=FRESH_SYMBOL, expiry="2026-04")
    message = write_message(bars, symbol=FRESH_SYMBOL, expiry="2026-04")

    result = result_from(service.bus.request("bar_store.write", encode(message)))

    assert result.inserted == 1
    assert table_rows(config.data_dir, TableName.BARS)[0]["symbol"] == FRESH_SYMBOL
    assert Path(config.data_dir, f"symbol={FRESH_SYMBOL}", "year=2026").exists()
