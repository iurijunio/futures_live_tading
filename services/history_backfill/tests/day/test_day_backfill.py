import asyncio
from dataclasses import dataclass, replace
from datetime import date

import pytest
from backfill_support import (
    FIXED_NS,
    NS_PER_MINUTE,
    START_NS,
    TEST_EXPIRY,
    TEST_SYMBOL,
    FakeBus,
    bar,
    session_bounds,
    windows_for,
    write_result,
)
from contracts.alerts import AlertKind, decode_alert
from contracts.bar_store import (
    MAX_BARS_PER_BATCH,
    SCHEMA_VERSION,
    BatchDayResult,
    CommitBatch,
    CommitBatchResult,
    ContractKey,
    FlagCounts,
    MarkFinalResult,
    StageBars,
    StageBarsResult,
    StoreError,
    StoreErrorCode,
    decode_message,
)
from contracts.reference import ReferenceData
from contracts.subjects import ALERTS_HISTORY_BACKFILL, BAR_STORE_BATCH, BAR_STORE_WRITE
from daily_support import logs
from domain.bar_status import DayStatus
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.day import DayBackfill, DayInput, DayResult
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.store import AlertPublisher, StoreClient
from nats.errors import NoRespondersError

DAY = date(2026, 4, 1)
TRIES = 3
LARGE_BATCH_COUNT = 2 * MAX_BARS_PER_BATCH + 501
CONTRACT_FIELDS = {"symbol": TEST_SYMBOL, "expiry": TEST_EXPIRY}
ZERO_FLAGS = FlagCounts(0, 0, 0, 0, 0, 0, 0)
BATCH_REQUESTS = 2


def contract_for(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    contracts = generate_contracts(instrument, calendar, 2026, 2026)
    return next(item for item in contracts if item.expiry == TEST_EXPIRY)


def bars_from(start: int, count: int, *, skip: tuple[int, int] | None = None) -> tuple[object, ...]:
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

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        return self.result


def make_fetcher(
    reference: ReferenceData,
    bars: tuple[object, ...],
    *,
    day: date = DAY,
    **outcome_fields: object,
) -> ScriptedFetcher:
    _start, end = session_bounds(reference, day)
    complete = FetchOutcome(True, True, True, TRIES, end + 30 * NS_PER_MINUTE)
    outcome = replace(complete, **outcome_fields)
    return ScriptedFetcher(FetchResult(bars, outcome))


def service(
    reference: ReferenceData, fetcher: ScriptedFetcher, bus: FakeBus, clock: int, publisher: object = None
) -> DayBackfill:
    alerts = AlertPublisher(publisher if publisher is not None else bus)
    return DayBackfill(
        fetcher, StoreClient(bus, reference.registry), alerts, windows_for(reference), lambda: clock
    )


def batch_replies(
    bars: tuple[object, ...], *, status: DayStatus | None = DayStatus.FINAL
) -> tuple[StageBarsResult, CommitBatchResult]:
    entry = BatchDayResult(
        ContractKey(TEST_SYMBOL, TEST_EXPIRY),
        DAY.isoformat(),
        status,
        None,
        None,
        len(bars),
        0,
        0,
        ZERO_FLAGS,
        [],
        False,
        1,
    )
    return StageBarsResult(SCHEMA_VERSION, "batch", len(bars)), CommitBatchResult(SCHEMA_VERSION, 1, [entry])


async def _settle(
    reference: ReferenceData, fetcher: ScriptedFetcher, bus: FakeBus, options: "Options"
) -> DayResult:
    start, end = session_bounds(reference, options.day)
    result = await fetcher.fetch_range(TEST_SYMBOL, TEST_EXPIRY, start, end)
    clock = options.clock if options.clock is not None else end + 30 * NS_PER_MINUTE
    backfill = service(reference, fetcher, bus, clock, options.publisher)
    results = await backfill.settle_many(
        contract_for(reference), [DayInput(options.day, result, (start, end))]
    )
    return results[0]


@dataclass(frozen=True, slots=True)
class Options:
    day: date = DAY
    clock: int | None = None
    publisher: object = None


def run_day(
    reference: ReferenceData, fetcher: ScriptedFetcher, bus: FakeBus, options: Options | None = None
) -> DayResult:
    return asyncio.run(_settle(reference, fetcher, bus, options or Options()))


def run_hole(
    reference: ReferenceData,
    fetcher: ScriptedFetcher,
    bus: FakeBus,
    publisher: object = None,
) -> DayResult:
    clock = session_bounds(reference)[1] + 30 * NS_PER_MINUTE
    backfill = service(reference, fetcher, bus, clock, publisher)
    return asyncio.run(backfill.retry_hole(contract_for(reference), DAY, above=0))


def batch_messages(bus: FakeBus, reference: ReferenceData) -> list[object]:
    return [
        decode_message(payload, reference.registry)
        for subject, payload in bus.requests
        if subject == BAR_STORE_BATCH
    ]


def test_full_day_is_staged_and_marked_final(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    count = (end - start) // NS_PER_MINUTE
    bars = bars_from(start, count)
    fetcher = make_fetcher(reference, bars)
    bus.reply_with(*batch_replies(bars))

    result = run_day(reference, fetcher, bus)

    assert fetcher.calls == [(TEST_SYMBOL, TEST_EXPIRY, start, end)]
    messages = batch_messages(bus, reference)
    assert len(messages) == BATCH_REQUESTS
    stage, commit = messages
    assert isinstance(stage, StageBars) and isinstance(commit, CommitBatch)
    assert len(stage.bars) == count
    assert stage.fetch_record.caller == "history_backfill"
    assert (stage.fetch_record.requested_start, stage.fetch_record.requested_end) == (start, end)
    assert result.status is DayStatus.FINAL and result.error is None and result.has_bars
    assert [item["event"] for item in logs(capsys)] == ["day_written", "day_final"]


def test_gaps_are_marked_final_after_the_tries(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    count = (end - start) // NS_PER_MINUTE
    bars = bars_from(start, count, skip=(100, 110))
    fetcher = make_fetcher(reference, bars, tries=TRIES)
    bus.reply_with(*batch_replies(bars, status=DayStatus.FINAL_WITH_GAPS))

    result = run_day(reference, fetcher, bus)

    stage, commit = batch_messages(bus, reference)
    assert isinstance(stage, StageBars) and len(stage.bars) == count - 10
    assert isinstance(commit, CommitBatch)
    assert result.status is DayStatus.FINAL_WITH_GAPS and result.has_bars
    assert stage.fetch_record.complete and stage.fetch_record.connected_before


@pytest.mark.parametrize("field", ["connected_after", "complete"])
def test_unusable_fetch_is_staged_but_not_marked_final(
    field: str, reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    bars = bars_from(start, 3)
    fetcher = make_fetcher(reference, bars, **{field: False})
    bus.reply_with(*batch_replies(bars, status=None))

    result = run_day(reference, fetcher, bus)

    stage, commit = batch_messages(bus, reference)
    assert isinstance(stage, StageBars) and isinstance(commit, CommitBatch)
    assert stage.fetch_record.complete is (field != "complete")
    assert stage.fetch_record.connected_after is (field != "connected_after")
    assert commit.marks == []
    assert result.status is None and result.error is None
    entries = logs(capsys)
    assert [item["event"] for item in entries] == ["day_written", "day_skipped"]
    reason = "fetch_incomplete" if field == "complete" else "fetch_disconnected"
    assert any(item["event"] == "day_skipped" and item.get("reason") == reason for item in entries)


def test_fetch_before_close_is_not_marked_final(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    bars = bars_from(start, 3)
    fetcher = make_fetcher(reference, bars, fetched_at=end - NS_PER_MINUTE)
    bus.reply_with(*batch_replies(bars, status=None))

    result = run_day(reference, fetcher, bus)

    stage, commit = batch_messages(bus, reference)
    assert isinstance(stage, StageBars) and isinstance(commit, CommitBatch)
    assert commit.marks == []
    assert result.status is None
    assert [subject for subject, _ in bus.requests] == [BAR_STORE_BATCH, BAR_STORE_BATCH]
    entries = logs(capsys)
    assert any(
        item["event"] == "day_skipped" and item.get("reason") == "fetch_before_close" for item in entries
    )


def test_day_without_a_session_is_not_marked_final(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    day = date(2025, 12, 25)
    outcome = FetchOutcome(True, True, True, TRIES, FIXED_NS)
    fetcher = ScriptedFetcher(FetchResult((), outcome))
    backfill = service(reference, fetcher, bus, FIXED_NS)
    inputs = [DayInput(day, FetchResult((), outcome), (START_NS, START_NS + 3 * NS_PER_MINUTE))]

    result = asyncio.run(backfill.settle_many(contract_for(reference), inputs))[0]

    assert result.status is None and result.error is None
    assert bus.requests == []
    entries = logs(capsys)
    assert any(item["event"] == "day_skipped" and item.get("reason") == "no_session" for item in entries)


def test_session_open_is_not_marked_final(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    bars = bars_from(start, 3)
    fetcher = make_fetcher(reference, bars)
    bus.reply_with(*batch_replies(bars, status=None))

    result = run_day(reference, fetcher, bus, Options(clock=end - NS_PER_MINUTE))

    stage, commit = batch_messages(bus, reference)
    assert isinstance(stage, StageBars) and isinstance(commit, CommitBatch)
    assert commit.marks == []
    assert result.status is None
    entries = logs(capsys)
    assert any(item["event"] == "day_skipped" and item.get("reason") == "session_open" for item in entries)


def test_batches_are_bounded_and_each_carries_a_fetch_record(reference: ReferenceData) -> None:
    bus = FakeBus(reference.registry)
    start, end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, LARGE_BATCH_COUNT))
    bus.reply_with(*[write_result() for _ in range(3)], MarkFinalResult(SCHEMA_VERSION, DayStatus.FINAL))
    clock = end + 30 * NS_PER_MINUTE
    backfill = service(reference, fetcher, bus, clock)

    result = asyncio.run(backfill.retry_hole(contract_for(reference), DAY, above=0))

    writes = [
        decode_message(payload, reference.registry)
        for subject, payload in bus.requests
        if subject == "bar_store.write"
    ]
    assert [len(item.bars) for item in writes] == [MAX_BARS_PER_BATCH, MAX_BARS_PER_BATCH, 501]
    assert sum(len(item.bars) for item in writes) == LARGE_BATCH_COUNT
    assert all(item.fetch_record.caller == "history_backfill" for item in writes)
    assert result.status is DayStatus.FINAL


def test_final_day_guard_alerts_and_sends_no_force(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    bars = bars_from(start, 3)
    fetcher = make_fetcher(reference, bars)
    bus.reply_with(
        write_result(), StoreError(SCHEMA_VERSION, StoreErrorCode.FINAL_DAY_GUARD, "too many changes")
    )

    result = run_hole(reference, fetcher, bus)
    entries = logs(capsys)

    writes = [
        decode_message(payload, reference.registry)
        for subject, payload in bus.requests
        if subject == BAR_STORE_WRITE
    ]
    assert writes and all(item.force is False for item in writes)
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
    assert alert.trade_date == DAY.isoformat()


def test_other_store_error_is_logged_and_alerted(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    bars = bars_from(start, 3)
    fetcher = make_fetcher(reference, bars)
    bus.reply_with(write_result(), StoreError(SCHEMA_VERSION, StoreErrorCode.STORAGE_FAILURE, "disk full"))

    result = run_hole(reference, fetcher, bus)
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


class FailingPublisher:
    async def publish(self, subject: str, payload: bytes) -> None:
        raise NoRespondersError("bus is down")


def test_failed_alert_publish_keeps_the_store_error(
    reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = FakeBus(reference.registry)
    start, _end = session_bounds(reference)
    fetcher = make_fetcher(reference, bars_from(start, 3))
    bus.reply_with(write_result(), StoreError(SCHEMA_VERSION, StoreErrorCode.STORAGE_FAILURE, "disk full"))

    result = run_hole(reference, fetcher, bus, FailingPublisher())

    assert result.error is StoreErrorCode.STORAGE_FAILURE and result.status is None
    assert any(item.get("event") == "alert_publish_failed" for item in logs(capsys))
