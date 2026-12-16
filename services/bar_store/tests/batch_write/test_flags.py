from datetime import UTC, datetime

from bar_store.config import StorageConfig
from contracts.bar_files import TableName
from domain.batch_checks.models import NS_PER_MINUTE
from domain.calendar import expected_minutes
from support import (
    ServiceBundle,
    bar,
    encode,
    result_from,
    session_bars,
    table_rows,
    to_ns,
    write_message,
)

DAY = datetime(2026, 4, 8, tzinfo=UTC).date()
HOLIDAY = datetime(2025, 12, 25, 15, tzinfo=UTC)
PRICE = 1_000_000
ZERO_BARS = 2
SUSPECT_BARS = 1


def _send(service: ServiceBundle, bars: object) -> object:
    return result_from(service.bus.request("bar_store.write", encode(write_message(bars))))


def _stored_flag(config: StorageConfig, ts: int) -> list[str]:
    rows = table_rows(config.data_dir, TableName.BARS)
    return next(row for row in rows if row["ts"] == ts)["flags"]


def test_zero_volume_and_suspect_flags_are_stored_and_counted(
    config: StorageConfig, service: ServiceBundle
) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(DAY, schedule, count=3)
    base = bar(bars[0].ts, high=PRICE + 100, low=PRICE - 100)
    flat = bar(bars[1].ts, price=PRICE, volume=0)
    suspect = bar(bars[2].ts, price=PRICE, high=PRICE + 100, low=PRICE - 100, volume=0)

    result = _send(service, [base, flat, suspect])

    assert result.flags.zero_volume == ZERO_BARS
    assert result.flags.suspect == SUSPECT_BARS
    assert _stored_flag(config, flat.ts) == ["zero_volume"]
    assert set(_stored_flag(config, suspect.ts)) == {"zero_volume", "suspect"}
    assert table_rows(config.data_dir, TableName.LOAD_LOG)[0]["flagged"] == ZERO_BARS


def test_outlier_uses_the_prior_sixty_bars(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    prior = session_bars(DAY, schedule, count=60, volume=100)
    _send(service, prior)
    value = bar(prior[-1].ts + NS_PER_MINUTE, price=PRICE, high=PRICE + 10_000)

    result = _send(service, [value])

    assert result.flags.outlier == 1
    assert "outlier" in _stored_flag(config, value.ts)


def test_volume_spike_uses_the_same_minute_of_prior_days(
    config: StorageConfig, service: ServiceBundle
) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    for day in (datetime(2026, 4, 6, tzinfo=UTC).date(), datetime(2026, 4, 7, tzinfo=UTC).date()):
        minute = expected_minutes(day, schedule)[0].start
        _send(service, [bar(to_ns(minute), volume=100)])
    spike_at = expected_minutes(DAY, schedule)[0].start
    spike = bar(to_ns(spike_at), volume=5_000)

    result = _send(service, [spike])

    assert result.flags.volume_spike == 1
    assert "volume_spike" in _stored_flag(config, spike.ts)


def test_stale_continues_an_open_run(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    prior = session_bars(DAY, schedule, count=4, volume=250)
    _send(service, prior)
    value = bar(prior[-1].ts + NS_PER_MINUTE, volume=250)

    result = _send(service, [value])

    assert result.flags.stale == 1
    assert "stale" in _stored_flag(config, value.ts)


def test_calendar_mismatch_names_the_holiday_row(config: StorageConfig, service: ServiceBundle) -> None:
    value = bar(to_ns(HOLIDAY), volume=100)

    result = _send(service, [value])

    assert result.flags.calendar_mismatch == 1
    assert result.calendar_mismatch[0].ts == value.ts
    assert result.calendar_mismatch[0].row_key == HOLIDAY.date().isoformat()
    assert result.calendar_mismatch[0].calendar_file.endswith("equity_index.toml")
    assert "calendar_mismatch" in _stored_flag(config, value.ts)
