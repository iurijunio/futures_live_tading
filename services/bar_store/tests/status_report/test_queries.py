from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from bar_store.status_report.reader import MAX_REPLY_BYTES
from contracts.bar_files import TableName
from contracts.bar_store import SCHEMA_VERSION, ContractKey, LastTs, StatusReport
from contracts.subjects import BAR_STORE_WRITE
from domain.bar_status import DayKind, DayStatus, MinuteStatus
from support import (
    BENCH_SYMBOL,
    FIXED_NOW,
    FRESH_SYMBOL,
    TEST_SYMBOL,
    ServiceBundle,
    bar,
    encode,
    fetch,
    final_message,
    last_ts_result_from,
    mark_result_from,
    report_from,
    result_from,
    session_bars,
    table_rows,
    to_ns,
    write_message,
)

EXPIRY = "2026-04"
MINUTE_NS = 60_000_000_000
LATER_NOW = datetime(2026, 4, 21, 12, tzinfo=UTC)
FULL_YEAR_DAYS = 250


def test_last_ts_returns_max_for_stored_contract_and_none_for_empty(
    pair_service: ServiceBundle,
    pair_reference: Any,
) -> None:
    day = date(2026, 4, 6)
    bars = session_bars(day, pair_reference.calendar_groups["equity_index"], symbol=TEST_SYMBOL)
    _write(pair_service, bars)

    assert _last_ts(pair_service, TEST_SYMBOL) == bars[-1].ts
    assert _last_ts(pair_service, FRESH_SYMBOL) is None


def test_report_covers_data_day_statuses_and_kinds(
    pair_service: ServiceBundle,
    pair_reference: Any,
) -> None:
    schedule = pair_reference.calendar_groups["equity_index"]
    partial = session_bars(date(2026, 4, 7), schedule)[:10]
    complete = session_bars(date(2026, 4, 8), schedule)
    final = session_bars(date(2026, 4, 9), schedule)
    _write(pair_service, partial, record=fetch(partial[0].ts, partial[-1].ts + MINUTE_NS, complete=False))
    _write(pair_service, complete)
    _write(pair_service, final)
    for day in (date(2026, 4, 9), date(2026, 4, 13)):
        _final(pair_service, day)

    report = _report(pair_service, date(2026, 3, 31), date(2026, 4, 20))
    days = {item.trade_date: item for item in report.days}
    statuses = {item.status for item in report.days}
    _assert_statuses(days)

    assert {item.kind for item in report.days} == {DayKind.NORMAL, DayKind.IRREGULAR}
    assert days["2026-04-03"].reason == "holiday_closed"
    assert days["2026-04-03"].calendar_row is not None
    assert days["2026-04-03"].calendar_row.row_key == "2026-04-03"
    assert DayStatus.IN_PROGRESS not in statuses


def test_early_close_day_names_its_calendar_row(pair_service: ServiceBundle) -> None:
    report = _report(
        pair_service,
        date(2026, 2, 16),
        date(2026, 2, 16),
        contract=(TEST_SYMBOL, "2026-02"),
    )

    assert report.days[0].kind is DayKind.IRREGULAR
    assert report.days[0].reason == "early_close"
    assert report.days[0].calendar_row is not None
    assert report.days[0].calendar_row.row_key == "2026-02-16"


def test_report_marks_an_unfinished_session_in_progress(
    pair_service: ServiceBundle,
) -> None:
    day = date(2026, 4, 15)
    as_of = datetime(2026, 4, 15, 0, 30, tzinfo=UTC)

    report = _report(pair_service, day, day, as_of=as_of)

    assert report.days[0].status is DayStatus.IN_PROGRESS
    assert {group.status for group in report.days[0].minutes} <= {
        MinuteStatus.IN_PROGRESS,
        MinuteStatus.MISSING,
        MinuteStatus.OUTSIDE_SESSION,
    }


def test_unknown_year_and_unchecked_expiry_have_no_holes(pair_service: ServiceBundle) -> None:
    unknown = _report(
        pair_service,
        date(2028, 4, 17),
        date(2028, 4, 17),
        contract=(TEST_SYMBOL, "2028-04"),
        as_of=datetime(2028, 4, 20, 12, tzinfo=UTC),
    )
    unverified = _report(
        pair_service,
        date(2027, 4, 16),
        date(2027, 4, 16),
        contract=(FRESH_SYMBOL, "2027-04"),
        as_of=datetime(2027, 4, 20, 12, tzinfo=UTC),
    )

    assert unknown.days[0].status is DayStatus.UNKNOWN_CALENDAR
    assert unverified.days[0].status is DayStatus.UNVERIFIED_CALENDAR
    for report in (unknown, unverified):
        statuses = {group.status for group in report.days[0].minutes}
        assert MinuteStatus.MISSING not in statuses


def test_market_wide_gap_needs_two_symbols_and_fifteen_minutes(
    pair_service: ServiceBundle,
    pair_reference: Any,
) -> None:
    schedule = pair_reference.calendar_groups["equity_index"]
    day = date(2026, 4, 16)
    gap_start = to_ns(datetime(2026, 4, 16, 0, tzinfo=UTC))
    gap_end = gap_start + 15 * MINUTE_NS
    for symbol in (TEST_SYMBOL, FRESH_SYMBOL):
        bars = session_bars(day, schedule, symbol=symbol)
        trimmed = tuple(item for item in bars if not gap_start <= item.ts < gap_end)
        _write(pair_service, trimmed, symbol=symbol)

    report = _report(pair_service, day, day)
    assert report.days[0].kind is DayKind.IRREGULAR
    assert report.days[0].reason == "market_wide_gap"
    assert MinuteStatus.MISSING not in {group.status for group in report.days[0].minutes}

    one_minute = bar(gap_start, symbol=TEST_SYMBOL)
    _write(pair_service, (one_minute,), record=fetch(gap_start, gap_start + MINUTE_NS))
    shorter = _report(pair_service, day, day)
    assert shorter.days[0].reason is None
    assert shorter.days[0].kind is DayKind.NORMAL

    remaining = tuple(bar(gap_start + offset * MINUTE_NS, symbol=TEST_SYMBOL) for offset in range(1, 15))
    _write(pair_service, remaining, record=fetch(gap_start + MINUTE_NS, gap_end))
    one_symbol = _report(pair_service, day, day)
    assert one_symbol.days[0].reason is None
    assert one_symbol.days[0].kind is DayKind.NORMAL


def test_fragmented_year_reply_is_capped_and_can_continue(service: ServiceBundle) -> None:
    reference = service.writer.reference
    schedule = reference.calendar_groups["equity_index"]
    for day in _contract_days(schedule, date(2026, 4, 1), date(2026, 4, 28)):
        bars = session_bars(day, schedule, symbol=BENCH_SYMBOL, expiry=EXPIRY)
        _write(service, bars[::2], symbol=BENCH_SYMBOL, expiry=EXPIRY)

    first = _report(
        service,
        date(2026, 1, 1),
        date(2026, 12, 31),
        contract=(BENCH_SYMBOL, EXPIRY),
        as_of=datetime(2026, 5, 1, tzinfo=UTC),
    )
    last_date = date.fromisoformat(first.days[-1].trade_date)
    second = _report(
        service,
        last_date + timedelta(days=1),
        date(2026, 12, 31),
        contract=(BENCH_SYMBOL, EXPIRY),
        as_of=datetime(2026, 5, 1, tzinfo=UTC),
    )

    assert len(encode(first)) <= MAX_REPLY_BYTES
    assert len(first.days) > 1
    assert [item.trade_date for item in first.days] == sorted(item.trade_date for item in first.days)
    assert len(first.days) < FULL_YEAR_DAYS
    assert second.days[0].trade_date > first.days[-1].trade_date


def test_final_gap_fill_records_its_time_and_reopens_the_day(
    pair_service: ServiceBundle,
    pair_reference: Any,
) -> None:
    schedule = pair_reference.calendar_groups["equity_index"]
    day = date(2026, 4, 8)
    bars = session_bars(day, schedule)
    missing = bars[40]
    gap_end = missing.ts + MINUTE_NS
    _write_segments(pair_service, TEST_SYMBOL, bars, missing.ts, gap_end)
    _final(pair_service, day)

    before = _report(pair_service, day, day)
    assert before.days[0].status is DayStatus.FINAL_WITH_GAPS
    gaps = _gaps(pair_service)
    assert len(gaps) == 1
    assert gaps[0]["start"] == missing.ts
    assert gaps[0]["filled_at"] is None

    pair_service.writer.clock = lambda: LATER_NOW
    _write(
        pair_service,
        (bar(missing.ts),),
        record=fetch(missing.ts, gap_end),
    )

    after = _report(pair_service, day, day, as_of=LATER_NOW)
    filled = _gaps(pair_service)
    assert after.days[0].status is DayStatus.COMPLETE
    assert len(filled) == 1
    assert filled[0]["filled_at"] == to_ns(LATER_NOW)


def _assert_statuses(days: dict[str, Any]) -> None:
    assert [
        days[str(day)].status
        for day in (
            date(2026, 3, 31),
            date(2026, 4, 2),
            date(2026, 4, 3),
            date(2026, 4, 6),
            date(2026, 4, 7),
            date(2026, 4, 8),
            date(2026, 4, 9),
            date(2026, 4, 13),
            date(2026, 4, 20),
        )
    ] == [
        DayStatus.NO_DATA,
        DayStatus.NO_DATA,
        DayStatus.CLOSED,
        DayStatus.NO_DATA,
        DayStatus.PARTIAL,
        DayStatus.COMPLETE,
        DayStatus.FINAL,
        DayStatus.FINAL_NO_DATA,
        DayStatus.EXPIRED,
    ]


def _contract_days(schedule: Any, first: date, last: date) -> tuple[date, ...]:
    days: list[date] = []
    current = first
    while current <= last:
        if session_bars(current, schedule):
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def _last_ts(bundle: ServiceBundle, symbol: str, expiry: str = EXPIRY) -> int | None:
    message = LastTs(schema_version=SCHEMA_VERSION, contract=ContractKey(symbol, expiry))
    result = last_ts_result_from(bundle.bus.request("bar_store.last_ts", encode(message)))
    return result.ts


def _report(
    bundle: ServiceBundle,
    first: date,
    last: date,
    *,
    contract: tuple[str, str] = (TEST_SYMBOL, EXPIRY),
    as_of: datetime = FIXED_NOW,
) -> Any:
    message = StatusReport(
        schema_version=SCHEMA_VERSION,
        contract=ContractKey(*contract),
        first_trade_date=first.isoformat(),
        last_trade_date=last.isoformat(),
        as_of=to_ns(as_of),
    )
    return report_from(bundle.bus.request("bar_store.status", encode(message)))


def _write(
    bundle: ServiceBundle,
    bars: Sequence[Any],
    **options: Any,
) -> None:
    result_from(bundle.bus.request(BAR_STORE_WRITE, encode(write_message(bars, **options))))


def _write_segments(
    bundle: ServiceBundle,
    symbol: str,
    bars: Sequence[Any],
    gap_start: int,
    gap_end: int,
) -> None:
    before = tuple(item for item in bars if item.ts < gap_start)
    after = tuple(item for item in bars if item.ts >= gap_end)
    for part in (before, after):
        record = fetch(part[0].ts, part[-1].ts + MINUTE_NS)
        _write(bundle, part, symbol=symbol, record=record)


def _final(bundle: ServiceBundle, day: date) -> None:
    fetched_at = to_ns(datetime(day.year, day.month, day.day, 2, tzinfo=UTC))
    result = mark_result_from(
        bundle.bus.request(
            "bar_store.mark_final",
            encode(final_message(day, fetched_at=fetched_at)),
        )
    )
    assert result.status in {
        DayStatus.FINAL,
        DayStatus.FINAL_WITH_GAPS,
        DayStatus.FINAL_NO_DATA,
    }


def _gaps(bundle: ServiceBundle) -> list[dict[str, object]]:
    return [
        row
        for row in table_rows(bundle.store.config.data_dir, TableName.KNOWN_GAPS)
        if row["symbol"] == TEST_SYMBOL and row["expiry"] == EXPIRY
    ]
