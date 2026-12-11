from datetime import date, timedelta
from time import perf_counter

import pyarrow.parquet as pq
import pytest
from bar_store.config import StorageConfig
from contracts.bar_files import TableName, current_files
from domain.calendar import expected_minutes
from domain.expiry import ExpiryCalendar, generate_contracts
from support import (
    BENCH_SYMBOL,
    ServiceBundle,
    bar,
    encode,
    fetch,
    result_from,
    to_ns,
    write_message,
)

YEAR = 2026
MINUTE = timedelta(minutes=1)
MINUTE_NS = 60_000_000_000
DAY_LIMIT_SECONDS = 1.0
YEAR_LIMIT_SECONDS = 300.0


def _contracts(service: ServiceBundle) -> tuple[object, ...]:
    reference = service.writer.reference
    instrument = reference.registry.get(BENCH_SYMBOL)
    schedule = reference.calendar_groups[instrument.calendar_group]
    holidays = reference.holidays[instrument.calendar_group]
    return generate_contracts(instrument, ExpiryCalendar(schedule, holidays), YEAR, YEAR)


def _active_expiry(service: ServiceBundle, day: date, contracts: tuple[object, ...]) -> str | None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    session = expected_minutes(day, schedule)
    if not session:
        return None
    for contract in contracts:
        if session[0].start >= contract.first_minute and session[-1].end <= contract.last_minute:
            return contract.expiry
    return None


def _day_bars(service: ServiceBundle, day: date, expiry: str) -> list[object]:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    values: list[object] = []
    for minute_range in expected_minutes(day, schedule):
        current = minute_range.start
        while current < minute_range.end:
            values.append(bar(to_ns(current), symbol=BENCH_SYMBOL, expiry=expiry))
            current += MINUTE
    return values


def _eligible_days(service: ServiceBundle) -> tuple[tuple[date, str], ...]:
    contracts = _contracts(service)
    first = date(YEAR, 1, 1)
    return tuple(
        (day, expiry)
        for offset in range(365)
        for day in (first.fromordinal(first.toordinal() + offset),)
        if (expiry := _active_expiry(service, day, contracts)) is not None
    )


def _send(service: ServiceBundle, bars: list[object], expiry: str) -> object:
    record = fetch(bars[0].ts, bars[-1].ts + MINUTE_NS)
    message = write_message(bars, symbol=BENCH_SYMBOL, expiry=expiry, record=record)
    return result_from(service.bus.request("bar_store.write", encode(message)))


@pytest.mark.slow
def test_one_contract_year_in_daily_batches(config: StorageConfig, service: ServiceBundle) -> None:
    days = _eligible_days(service)
    total_bars = 0
    slowest = 0.0
    began = perf_counter()
    for day, expiry in days[:-1]:
        bars = _day_bars(service, day, expiry)
        batch_began = perf_counter()
        assert _send(service, bars, expiry).inserted == len(bars)
        slowest = max(slowest, perf_counter() - batch_began)
        total_bars += len(bars)
    year_elapsed = perf_counter() - began

    final_day, final_expiry = days[-1]
    final_bars = _day_bars(service, final_day, final_expiry)
    day_began = perf_counter()
    result = _send(service, final_bars, final_expiry)
    day_elapsed = perf_counter() - day_began
    total_bars += len(final_bars)

    print(f"one contract-year: {len(days)} daily batches, {total_bars} bars, {year_elapsed:.3f}s")
    print(f"one-day batch: {final_day}, {len(final_bars)} bars, {day_elapsed:.3f}s")
    print(f"slowest batch: {slowest:.3f}s")
    assert result.inserted == len(final_bars)
    manifest = current_files(config.data_dir)
    assert manifest is not None
    stored = sum(
        pq.ParquetFile(config.data_dir / path).metadata.num_rows for path in manifest.tables[TableName.BARS]
    )
    assert stored == total_bars
    assert year_elapsed < YEAR_LIMIT_SECONDS
    assert day_elapsed < DAY_LIMIT_SECONDS
