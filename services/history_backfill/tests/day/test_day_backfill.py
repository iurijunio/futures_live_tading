import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from backfill_support import (
    NS_PER_MINUTE,
    TEST_EXPIRY,
    TEST_SYMBOL,
    FakeBus,
    bar,
    decode_requests,
    write_result,
)
from contracts.alerts import AlertKind, decode_alert
from contracts.bar_store import (
    MAX_BARS_PER_BATCH,
    MarkFinal,
    MarkFinalResult,
    StoreError,
    StoreErrorCode,
    WriteBars,
)
from contracts.bars import BarMessage
from contracts.reference import ReferenceData
from contracts.subjects import ALERTS_HISTORY_BACKFILL
from domain.bar_status import DayStatus
from domain.calendar import expected_minutes
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.day import DayBackfill, DayResult
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.store import AlertPublisher, StoreClient

DAY = date(2026, 4, 1)
TRIES = 3
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
LARGE_BATCH_COUNT = 2 * MAX_BARS_PER_BATCH + 501
FULL_DAY_MESSAGES = 2
CONTRACT_FIELDS = {"symbol": TEST_SYMBOL, "expiry": TEST_EXPIRY}


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * 1_000


def session_bounds(reference: ReferenceData) -> tuple[int, int]:
    schedule = reference.calendar_groups[reference.registry.get(TEST_SYMBOL).calendar_group]
    session = expected_minutes(DAY, schedule)
    return to_ns(session[0].start), to_ns(session[-1].end)


def contract_for(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    contracts = generate_contracts(instrument, calendar, 2026, 2026)
    return next(item for item in contracts if item.expiry == TEST_EXPIRY)


def bars_from(start: int, count: int, *, skip: tuple[int, int] | None = None) -> tuple[BarMessage, ...]:
    return tuple(
        bar(start + index * NS_PER_MINUTE)
        for index in range(count)
        if skip is None or not skip[0] <= index < skip[1]
    )


class ScriptedFetcher:
    """Returns one scripted fetch and records the range it was asked for."""

    def __init__(self, result: FetchResult) -> None:
        self.result = result
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        return self.result


def make_fetcher(
    reference: ReferenceData,
    bars: tuple[BarMessage, ...],
    **outcome_fields: object,
) -> ScriptedFetcher:
    _start, end = session_bounds(reference)
    complete = FetchOutcome(True, True, True, TRIES, end + 30 * NS_PER_MINUTE)
    outcome = replace(complete, **outcome_fields)
    return ScriptedFetcher(FetchResult(bars, outcome))


def run_day(
    reference: ReferenceData,
    fetcher: ScriptedFetcher,
    bus: FakeBus,
    *,
    clock: int | None = None,
    force: bool = False,
) -> DayResult:
    _start, end = session_bounds(reference)
    now = end + 30 * NS_PER_MINUTE if clock is None else clock
    service = DayBackfill(
        fetcher,
        StoreClient(bus, reference.registry),
        AlertPublisher(bus),
        reference,
        lambda: now,
    )
    return asyncio.run(service.run(contract_for(reference), DAY, force=force))


def logs(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_full_day_is_written_and_marked_final(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    count = (end - start) // NS_PER_MINUTE
    fetcher = make_fetcher(reference, bars_from(start, count))
    bus.reply_with(write_result(inserted=count), MarkFinalResult(1, DayStatus.FINAL))

    result = run_day(reference, fetcher, bus)

    assert fetcher.calls == [(TEST_SYMBOL, TEST_EXPIRY, start, end)]
    messages = decode_requests(bus, reference.registry)
    assert len(messages) == FULL_DAY_MESSAGES
    write, final = messages
    assert isinstance(write, WriteBars) and isinstance(final, MarkFinal)
    assert len(write.bars) == count
    assert write.fetch_record.caller == "history_backfill"
    assert (write.fetch_record.requested_start, write.fetch_record.requested_end) == (start, end)
    assert (final.trade_date, final.fetch_record.fetched_at) == (DAY.isoformat(), end + 30 * NS_PER_MINUTE)
    assert result.status is DayStatus.FINAL and result.error is None
    assert [item["event"] for item in logs(capsys)] == ["day_written", "day_final"]


def test_gaps_are_marked_final_after_the_tries(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    count = (end - start) // NS_PER_MINUTE
    fetcher = make_fetcher(reference, bars_from(start, count, skip=(100, 110)), tries=TRIES)
    bus.reply_with(write_result(inserted=count - 10), MarkFinalResult(1, DayStatus.FINAL_WITH_GAPS))

    result = run_day(reference, fetcher, bus)

    assert result.status is DayStatus.FINAL_WITH_GAPS
    finals = [item for item in decode_requests(bus, reference.registry) if isinstance(item, MarkFinal)]
    assert len(finals) == 1
    assert finals[0].fetch_record.complete and finals[0].fetch_record.connected_before


def test_empty_day_is_marked_final_after_the_tries(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    fetcher = make_fetcher(reference, (), tries=TRIES)
    bus.reply_with(MarkFinalResult(1, DayStatus.FINAL_NO_DATA))

    result = run_day(reference, fetcher, bus)

    assert result.status is DayStatus.FINAL_NO_DATA
    messages = decode_requests(bus, reference.registry)
    assert len(messages) == 1 and isinstance(messages[0], MarkFinal)


@pytest.mark.parametrize("field", ["connected_after", "complete"])
def test_unusable_fetch_is_written_but_not_marked_final(field: str, reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3), **{field: False})
    bus.reply_with(write_result())

    result = run_day(reference, fetcher, bus)

    messages = decode_requests(bus, reference.registry)
    assert len(messages) == 1 and isinstance(messages[0], WriteBars)
    assert messages[0].fetch_record.complete is (field != "complete")
    assert messages[0].fetch_record.connected_after is (field != "connected_after")
    assert result.status is None and result.error is None
    assert [subject for subject, _ in bus.requests] == ["bar_store.write"]


def test_open_day_is_not_marked_final(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3))
    bus.reply_with(write_result())

    result = run_day(reference, fetcher, bus, clock=end - NS_PER_MINUTE)

    assert result.status is None
    assert [subject for subject, _ in bus.requests] == ["bar_store.write"]


def test_fetch_before_close_is_not_marked_final(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3), fetched_at=end - NS_PER_MINUTE)
    bus.reply_with(write_result())

    result = run_day(reference, fetcher, bus)

    assert result.status is None
    assert [subject for subject, _ in bus.requests] == ["bar_store.write"]
    assert any(item.get("reason") == "fetch_before_close" for item in logs(capsys))


def test_batches_are_bounded_and_each_carries_a_fetch_record(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, LARGE_BATCH_COUNT))
    bus.reply_with(*[write_result() for _ in range(3)], MarkFinalResult(1, DayStatus.FINAL))

    result = run_day(reference, fetcher, bus)
    messages = decode_requests(bus, reference.registry)
    writes = [item for item in messages if isinstance(item, WriteBars)]

    assert [len(item.bars) for item in writes] == [MAX_BARS_PER_BATCH, MAX_BARS_PER_BATCH, 501]
    assert sum(len(item.bars) for item in writes) == LARGE_BATCH_COUNT
    assert all(item.fetch_record.caller == "history_backfill" for item in writes)
    assert all(not item.force for item in writes)
    assert result.status is DayStatus.FINAL


def test_final_day_guard_alerts_and_sends_no_force(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3))
    bus.reply_with(StoreError(1, StoreErrorCode.FINAL_DAY_GUARD, "too many changes"))

    result = run_day(reference, fetcher, bus)
    messages = decode_requests(bus, reference.registry)
    entries = logs(capsys)

    assert len(messages) == 1 and isinstance(messages[0], WriteBars)
    assert not messages[0].force
    assert result.error is StoreErrorCode.FINAL_DAY_GUARD and result.status is None
    assert any(
        item["event"] == "final_day_guard"
        and item["contract"] == CONTRACT_FIELDS
        and item["trade_date"] == DAY.isoformat()
        and item["code"] == StoreErrorCode.FINAL_DAY_GUARD.value
        for item in entries
    )
    subject, payload = bus.published[0]
    alert = decode_alert(payload)
    assert subject == ALERTS_HISTORY_BACKFILL
    assert alert.kind is AlertKind.FINAL_DAY_GUARD
    assert alert.contract is not None
    assert (alert.contract.symbol, alert.contract.expiry) == (TEST_SYMBOL, TEST_EXPIRY)
    assert alert.trade_date == DAY.isoformat()


def test_other_store_error_is_logged_and_alerted(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3))
    bus.reply_with(write_result(), StoreError(1, StoreErrorCode.STORAGE_FAILURE, "disk full"))

    result = run_day(reference, fetcher, bus)
    entries = logs(capsys)
    subject, payload = bus.published[0]
    alert = decode_alert(payload)

    assert result.error is StoreErrorCode.STORAGE_FAILURE
    assert any(
        item["event"] == "store_error"
        and item["contract"] == CONTRACT_FIELDS
        and item["trade_date"] == DAY.isoformat()
        and item["code"] == StoreErrorCode.STORAGE_FAILURE.value
        for item in entries
    )
    assert subject == ALERTS_HISTORY_BACKFILL
    assert alert.kind is AlertKind.STORE_ERROR
    assert alert.detail == "storage_failure: disk full"


def test_force_is_passed_to_every_batch(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3))
    bus.reply_with(write_result(), MarkFinalResult(1, DayStatus.FINAL))

    result = run_day(reference, fetcher, bus, force=True)
    writes = [item for item in decode_requests(bus, reference.registry) if isinstance(item, WriteBars)]

    assert all(item.force for item in writes)
    assert result.status is DayStatus.FINAL
