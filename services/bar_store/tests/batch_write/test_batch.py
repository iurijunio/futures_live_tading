from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from bar_store.batch_write import BatchWriter
from bar_store.config import StorageConfig
from bar_store.storage import BarStore
from bar_store.storage.errors import StorageError
from contracts.bar_files import TableName, current_files
from contracts.bar_store import (
    SCHEMA_VERSION,
    BatchDayKey,
    BatchMark,
    CommitBatch,
    CommitBatchResult,
    ContractKey,
    StageBars,
    StoreError,
    StoreErrorCode,
    decode_message,
)
from contracts.reference import ReferenceData
from contracts.subjects import BAR_STORE_BATCH
from support import (
    FIXED_NOW,
    TEST_EXPIRY,
    TEST_SYMBOL,
    ServiceBundle,
    SimulatedCrashError,
    bar,
    encode,
    final_message,
    session_bars,
    table_rows,
    to_ns,
)

DAYS = (date(2026, 4, 6), date(2026, 4, 7))
EXTRA_DAYS = (date(2026, 4, 8), date(2026, 4, 9), date(2026, 4, 10))
BATCH_ID = "batch"
BARS_PER_DAY = 3
INITIAL_GENERATION = 1
FIRST_COMMIT_GENERATION = 2


def _stage_days(
    service: ServiceBundle,
    days: tuple[date, ...],
    *,
    bad_day: date | None = None,
    batch_id: str = BATCH_ID,
) -> list:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    messages: list = []
    staged: list[BatchDayKey] = []
    marks: list[BatchMark] = []
    contract = ContractKey(TEST_SYMBOL, TEST_EXPIRY)
    for day in days:
        bars = session_bars(day, schedule, count=BARS_PER_DAY)
        if day == bad_day:
            bars = (bar(to_ns(datetime(2026, 4, 20, 15, tzinfo=UTC))),)
        record = final_message(day, fetched_at=to_ns(FIXED_NOW)).fetch_record
        messages.append(
            StageBars(
                SCHEMA_VERSION,
                batch_id,
                day.isoformat(),
                contract,
                record,
                False,
                list(bars),
            )
        )
        staged.append(BatchDayKey(contract, day.isoformat()))
        marks.append(BatchMark(contract, day.isoformat(), record))
    messages.append(CommitBatch(SCHEMA_VERSION, batch_id, staged, marks))
    return messages


def _send_batch(service: ServiceBundle, messages: list) -> CommitBatchResult:
    payload = b""
    for message in messages:
        payload = service.bus.request(BAR_STORE_BATCH, encode(message))
    decoded = decode_message(payload, service.writer.reference.registry)
    assert isinstance(decoded, CommitBatchResult)
    return decoded


def test_one_request_of_days_is_one_commit_and_one_bar_file_per_symbol_year(
    config: StorageConfig, service: ServiceBundle
) -> None:
    before = current_files(config.data_dir)
    assert before is not None

    result = _send_batch(service, _stage_days(service, DAYS + EXTRA_DAYS))

    assert result.generation == before.generation + 1
    manifest = current_files(config.data_dir)
    assert manifest is not None
    assert len(manifest.tables[TableName.BARS]) == 1
    assert len(table_rows(config.data_dir, TableName.BARS)) == BARS_PER_DAY * len(DAYS + EXTRA_DAYS)
    assert len(table_rows(config.data_dir, TableName.FINAL_MARKS)) == len(DAYS + EXTRA_DAYS)


@pytest.mark.parametrize("days_count", [len(DAYS), len(EXTRA_DAYS)])
def test_commit_count_does_not_depend_on_days_in_the_request(
    config: StorageConfig, service: ServiceBundle, days_count: int
) -> None:
    all_days = DAYS + EXTRA_DAYS
    before = current_files(config.data_dir)
    assert before is not None

    result = _send_batch(service, _stage_days(service, all_days[:days_count]))

    assert result.generation == before.generation + 1
    assert result.generation == FIRST_COMMIT_GENERATION


def test_one_rejected_day_does_not_reject_the_other_days(
    config: StorageConfig, service: ServiceBundle
) -> None:
    days = DAYS + EXTRA_DAYS
    bad_day = EXTRA_DAYS[1]
    result = _send_batch(service, _stage_days(service, days, bad_day=bad_day))

    by_day = {item.trade_date: item for item in result.days}
    rejected = by_day[bad_day.isoformat()]
    assert rejected.error_code is not None
    assert rejected.error_code.value == "outside_contract_life"
    assert rejected.status is None
    stored_days = {row["trade_date"] for row in table_rows(config.data_dir, TableName.BARS)}
    assert stored_days == {day for day in days if day != bad_day}
    finals = {row["trade_date"] for row in table_rows(config.data_dir, TableName.FINAL_MARKS)}
    assert finals == {day for day in days if day != bad_day}
    logs = table_rows(config.data_dir, TableName.LOAD_LOG)
    assert {row["trade_date"] for row in logs} == stored_days


def test_stage_sent_twice_replaces_the_day_and_stores_it_once(
    config: StorageConfig, service: ServiceBundle
) -> None:
    messages = _stage_days(service, DAYS)
    stage = messages[0]
    messages.insert(1, stage)

    result = _send_batch(service, messages)

    day = DAYS[0].isoformat()
    entries = [item for item in result.days if item.trade_date == day]
    assert len(entries) == 1
    assert entries[0].error_code is None
    assert entries[0].status is not None and entries[0].status.value.startswith("final")
    assert entries[0].inserted == BARS_PER_DAY
    assert len(table_rows(config.data_dir, TableName.BARS)) == BARS_PER_DAY * len(DAYS)
    assert len(table_rows(config.data_dir, TableName.FINAL_MARKS)) == len(DAYS)


def test_expired_staged_batch_is_dropped_logged_and_rejected(
    config: StorageConfig, service: ServiceBundle, capsys: pytest.CaptureFixture[str]
) -> None:
    service.store.config = replace(config, staged_batch_timeout_seconds=5.0)
    now = [FIXED_NOW]
    service.writer.clock = lambda: now[0]
    messages = _stage_days(service, DAYS[:1])
    service.bus.request(BAR_STORE_BATCH, encode(messages[0]))
    now[0] = FIXED_NOW + timedelta(seconds=6)

    registry = service.writer.reference.registry
    dropped = decode_message(service.bus.request(BAR_STORE_BATCH, encode(messages[1])), registry)
    unknown = CommitBatch(SCHEMA_VERSION, "never-staged", [], [])
    unknown_reply = decode_message(
        service.bus.request(BAR_STORE_BATCH, encode(unknown)), service.writer.reference.registry
    )

    assert isinstance(dropped, StoreError) and dropped.code is StoreErrorCode.UNKNOWN_BATCH
    assert isinstance(unknown_reply, StoreError) and unknown_reply.code is StoreErrorCode.UNKNOWN_BATCH
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(item["event"] == "batch_dropped" and item["batch_id"] == BATCH_ID for item in logs)
    assert table_rows(config.data_dir, TableName.BARS) == []
    assert table_rows(config.data_dir, TableName.FINAL_MARKS) == []


def test_expired_completed_batch_is_not_logged_as_dropped(
    config: StorageConfig, service: ServiceBundle, capsys: pytest.CaptureFixture[str]
) -> None:
    service.store.config = replace(config, staged_batch_timeout_seconds=5.0)
    now = [FIXED_NOW]
    service.writer.clock = lambda: now[0]
    messages = _stage_days(service, DAYS[:1])
    for message in messages:
        service.bus.request(BAR_STORE_BATCH, encode(message))
    capsys.readouterr()
    now[0] = FIXED_NOW + timedelta(seconds=6)

    unknown = CommitBatch(SCHEMA_VERSION, "never-staged", [], [])
    service.bus.request(BAR_STORE_BATCH, encode(unknown))

    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert not any(item.get("event") == "batch_dropped" for item in logs)


def test_batch_with_only_final_marks_commits_as_final_no_data(
    config: StorageConfig, service: ServiceBundle
) -> None:
    day = DAYS[0]
    contract = ContractKey(TEST_SYMBOL, TEST_EXPIRY)
    record = final_message(day, fetched_at=to_ns(FIXED_NOW)).fetch_record
    message = CommitBatch(
        SCHEMA_VERSION,
        "empty",
        [],
        [BatchMark(contract, day.isoformat(), record)],
    )

    payload = service.bus.request(BAR_STORE_BATCH, encode(message))
    result = decode_message(payload, service.writer.reference.registry)

    assert isinstance(result, CommitBatchResult)
    assert len(result.days) == 1
    assert result.days[0].error_code is None
    assert result.days[0].status is not None and result.days[0].status.value == "final_no_data"
    assert table_rows(config.data_dir, TableName.BARS) == []
    assert len(table_rows(config.data_dir, TableName.FINAL_MARKS)) == 1


def test_commit_with_a_lost_staged_day_rejects_the_whole_batch(
    config: StorageConfig, service: ServiceBundle
) -> None:
    messages = _stage_days(service, DAYS)
    service.bus.request(BAR_STORE_BATCH, encode(messages[0]))

    payload = service.bus.request(BAR_STORE_BATCH, encode(messages[-1]))
    reply = decode_message(payload, service.writer.reference.registry)

    assert isinstance(reply, StoreError) and reply.code is StoreErrorCode.UNKNOWN_BATCH
    assert table_rows(config.data_dir, TableName.BARS) == []
    assert table_rows(config.data_dir, TableName.FINAL_MARKS) == []
    assert table_rows(config.data_dir, TableName.LOAD_LOG) == []
    manifest = current_files(config.data_dir)
    assert manifest is not None and manifest.generation == INITIAL_GENERATION


def test_retried_commit_returns_the_same_result_without_duplicate_rows(
    config: StorageConfig, service: ServiceBundle
) -> None:
    messages = _stage_days(service, DAYS)
    for message in messages[:-1]:
        service.bus.request(BAR_STORE_BATCH, encode(message))
    first_payload = service.bus.request(BAR_STORE_BATCH, encode(messages[-1]))
    second_payload = service.bus.request(BAR_STORE_BATCH, encode(messages[-1]))
    registry = service.writer.reference.registry
    first = decode_message(first_payload, registry)
    second = decode_message(second_payload, registry)

    assert isinstance(first, CommitBatchResult) and isinstance(second, CommitBatchResult)
    assert second == first
    assert len(table_rows(config.data_dir, TableName.BARS)) == BARS_PER_DAY * len(DAYS)
    assert len(table_rows(config.data_dir, TableName.FINAL_MARKS)) == len(DAYS)
    manifest = current_files(config.data_dir)
    assert manifest is not None and manifest.generation == FIRST_COMMIT_GENERATION


def _stage_and_commit(writer: BatchWriter, reference: ReferenceData, day: date) -> CommitBatchResult:
    bars = session_bars(day, reference.calendar_groups["equity_index"], count=BARS_PER_DAY)
    record = final_message(day, fetched_at=to_ns(FIXED_NOW)).fetch_record
    contract = ContractKey(TEST_SYMBOL, TEST_EXPIRY)
    writer.stage_bars(
        StageBars(SCHEMA_VERSION, BATCH_ID, day.isoformat(), contract, record, False, list(bars))
    )
    return writer.commit_batch(
        CommitBatch(
            SCHEMA_VERSION,
            BATCH_ID,
            [BatchDayKey(contract, day.isoformat())],
            [BatchMark(contract, day.isoformat(), record)],
        )
    )


def test_store_commit_error_keeps_the_failed_batch_absent_until_retry(
    config: StorageConfig,
    service: ServiceBundle,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = service.writer.reference.registry
    failed = _stage_days(service, DAYS)
    for message in failed[:-1]:
        service.bus.request(BAR_STORE_BATCH, encode(message))
    original = service.store.commit

    def fail(updates, *, replace_bar_groups: bool = True):
        service.store.commit = original
        raise StorageError("disk full")

    monkeypatch.setattr(service.store, "commit", fail)
    reply = decode_message(service.bus.request(BAR_STORE_BATCH, encode(failed[-1])), registry)

    assert isinstance(reply, StoreError) and reply.code is StoreErrorCode.STORAGE_FAILURE
    assert table_rows(config.data_dir, TableName.BARS) == []
    assert table_rows(config.data_dir, TableName.FINAL_MARKS) == []
    other_day = EXTRA_DAYS[:1]
    other = _stage_days(service, other_day, batch_id="other")
    for message in other:
        service.bus.request(BAR_STORE_BATCH, encode(message))
    assert {row["trade_date"] for row in table_rows(config.data_dir, TableName.BARS)} == set(other_day)
    assert {row["trade_date"] for row in table_rows(config.data_dir, TableName.FINAL_MARKS)} == set(other_day)
    retried = decode_message(service.bus.request(BAR_STORE_BATCH, encode(failed[-1])), registry)

    assert isinstance(retried, CommitBatchResult)
    assert all(item.error_code is None for item in retried.days)
    rows = table_rows(config.data_dir, TableName.BARS)
    assert len(rows) == BARS_PER_DAY * (len(DAYS) + len(other_day))
    assert len(table_rows(config.data_dir, TableName.FINAL_MARKS)) == len(DAYS) + len(other_day)


def test_batch_crash_before_manifest_leaves_nothing_and_restart_takes_it_again(
    config: StorageConfig, reference: ReferenceData
) -> None:
    def crash() -> None:
        raise SimulatedCrashError("stopped before the manifest switch")

    day = DAYS[0]
    store = BarStore(config, crash_hook=crash)
    store.start()
    writer = BatchWriter(store, reference, clock=lambda: FIXED_NOW)
    writer.start()
    try:
        with pytest.raises(SimulatedCrashError):
            _stage_and_commit(writer, reference, day)
    finally:
        writer.stop()
        store.close()
    manifest = current_files(config.data_dir)
    assert manifest is not None
    assert manifest.generation == INITIAL_GENERATION
    assert table_rows(config.data_dir, TableName.BARS) == []
    with BarStore(config) as restarted:
        restarted_writer = BatchWriter(restarted, reference, clock=lambda: FIXED_NOW)
        restarted_writer.start()
        try:
            result = _stage_and_commit(restarted_writer, reference, day)
        finally:
            restarted_writer.stop()
    assert result.generation == FIRST_COMMIT_GENERATION
    assert len(table_rows(config.data_dir, TableName.BARS)) == BARS_PER_DAY
    assert len(table_rows(config.data_dir, TableName.FINAL_MARKS)) == 1
