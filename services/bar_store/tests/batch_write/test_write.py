from datetime import UTC, datetime
from pathlib import Path

from bar_store.batch_write import BatchWriter
from bar_store.config import StorageConfig
from bar_store.storage import BarStore
from contracts.bar_files import TableName
from domain.batch_checks.models import NS_PER_MINUTE
from support import (
    FIXED_NOW,
    FRESH_SYMBOL,
    ROLL_SYMBOL,
    ServiceBundle,
    bar,
    encode,
    result_from,
    session_bars,
    storage_snapshot,
    table_rows,
    to_ns,
    write_message,
)

DAY = datetime(2026, 4, 8, tzinfo=UTC).date()
PRICE = 1_000_000
BAR_COUNT = 3
LOAD_ROWS = 1


def test_insert_then_resend_counts_unchanged(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(DAY, schedule, count=BAR_COUNT, price=PRICE)
    initial = storage_snapshot(config.data_dir)

    first = result_from(service.bus.request("bar_store.write", encode(write_message(bars))))
    after_insert = storage_snapshot(config.data_dir)
    second = result_from(service.bus.request("bar_store.write", encode(write_message(bars))))

    assert (first.inserted, first.corrected, first.unchanged) == (BAR_COUNT, 0, 0)
    assert (second.inserted, second.corrected, second.unchanged) == (0, 0, BAR_COUNT)
    assert second.generation == first.generation
    assert initial[0] == 1
    assert after_insert == storage_snapshot(config.data_dir)
    stored = table_rows(config.data_dir, TableName.BARS)
    assert len(stored) == BAR_COUNT
    assert [row["ts"] for row in stored] == [item.ts for item in bars]
    assert len(table_rows(config.data_dir, TableName.LOAD_LOG)) == LOAD_ROWS


def test_correction_replaces_values_and_logs_old_and_new(
    config: StorageConfig, service: ServiceBundle
) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    prior = session_bars(DAY, schedule, count=60, price=PRICE)
    service.bus.request("bar_store.write", encode(write_message(prior)))
    outlier = bar(prior[-1].ts + NS_PER_MINUTE, high=PRICE + 10_000)
    service.bus.request("bar_store.write", encode(write_message([outlier])))
    before = next(row for row in table_rows(config.data_dir, TableName.BARS) if row["ts"] == outlier.ts)
    assert "outlier" in before["flags"]

    changed = bar(outlier.ts, volume=200)
    result = result_from(service.bus.request("bar_store.write", encode(write_message([changed]))))

    assert (result.inserted, result.corrected, result.unchanged) == (0, 1, 0)
    assert result.flags.corrected == 1
    assert result.flags.outlier == 0
    stored = table_rows(config.data_dir, TableName.BARS)
    updated = next(row for row in stored if row["ts"] == changed.ts)
    assert updated["flags"] == ["corrected"]
    corrections = table_rows(config.data_dir, TableName.CORRECTIONS)
    assert len(corrections) == 1
    assert corrections[0]["old_high"] == PRICE + 10_000
    assert corrections[0]["new_high"] == PRICE
    assert corrections[0]["changed_at"] == to_ns(FIXED_NOW)


def test_batch_without_bars_commits_nothing(config: StorageConfig, service: ServiceBundle) -> None:
    message = write_message([])

    result = result_from(service.bus.request("bar_store.write", encode(message)))

    assert (result.inserted, result.corrected, result.unchanged) == (0, 0, 0)
    assert result.generation == 1
    assert table_rows(config.data_dir, TableName.BARS) == []
    assert table_rows(config.data_dir, TableName.LOAD_LOG) == []


def test_year_of_trading_day_follows_the_session_not_the_timestamp(
    config: StorageConfig, service: ServiceBundle
) -> None:
    ts = to_ns(datetime(2026, 12, 31, 23, tzinfo=UTC))
    message = write_message(
        [bar(ts, symbol=ROLL_SYMBOL, expiry="2027-01")],
        symbol=ROLL_SYMBOL,
        expiry="2027-01",
    )

    result = result_from(service.bus.request("bar_store.write", encode(message)))

    assert result.inserted == 1
    stored = table_rows(config.data_dir, TableName.BARS)
    assert stored[0]["trade_date"] == datetime(2027, 1, 1, tzinfo=UTC).date()
    assert Path(config.data_dir, f"symbol={ROLL_SYMBOL}", "year=2027").exists()
    assert not Path(config.data_dir, f"symbol={ROLL_SYMBOL}", "year=2026").exists()


def test_restart_loads_every_symbol_year_file(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    first = session_bars(DAY, schedule, count=1)
    second = session_bars(DAY, schedule, count=1, symbol=FRESH_SYMBOL, expiry="2026-04")
    service.bus.request("bar_store.write", encode(write_message(first)))
    service.bus.request(
        "bar_store.write", encode(write_message(second, symbol=FRESH_SYMBOL, expiry="2026-04"))
    )
    service.writer.stop()
    service.store.close()

    store = BarStore(config)
    store.start()
    writer = BatchWriter(store, service.writer.reference, clock=lambda: FIXED_NOW)
    writer.start()
    try:
        reply = writer.write(write_message(first))
        assert reply.unchanged == 1
    finally:
        writer.stop()
        store.close()


def test_fetch_record_is_stored_with_every_batch(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(DAY, schedule, count=1)
    message = write_message(bars)

    service.bus.request("bar_store.write", encode(message))

    records = table_rows(config.data_dir, TableName.FETCH_RECORDS)
    assert len(records) == 1
    assert records[0]["caller"] == message.fetch_record.caller
    assert records[0]["requested_start"] == message.fetch_record.requested_start
    assert records[0]["fetched_at"] == message.fetch_record.fetched_at
