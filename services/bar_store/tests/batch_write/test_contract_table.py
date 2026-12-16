from __future__ import annotations

from datetime import date

import pytest
from bar_store.batch_write.state import TableState
from bar_store.config import StorageConfig
from contracts.bar_files import TableName, current_files
from contracts.bar_store import (
    SCHEMA_VERSION,
    BatchDayKey,
    BatchMark,
    CommitBatch,
    ContractKey,
    StageBars,
    decode_message,
)
from contracts.subjects import BAR_STORE_BATCH
from support import (
    FIXED_NOW,
    TEST_EXPIRY,
    TEST_SYMBOL,
    ServiceBundle,
    encode,
    fetch,
    final_message,
    result_from,
    session_bars,
    table_rows,
    to_ns,
    write_message,
)

DAYS = (date(2026, 4, 6), date(2026, 4, 7))
UNORDERED_BARS = 5


def test_contract_table_is_built_once_per_contract_in_a_batch(
    service: ServiceBundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    builds: list[tuple[str, str]] = []
    original = TableState._contract_table

    def counted(self: TableState, symbol: str, expiry: str) -> object:
        key = (symbol, expiry)
        if key not in self._bars:
            builds.append(key)
        return original(self, symbol, expiry)

    monkeypatch.setattr(TableState, "_contract_table", counted)
    schedule = service.writer.reference.calendar_groups["equity_index"]
    contract = ContractKey(TEST_SYMBOL, TEST_EXPIRY)
    staged: list[BatchDayKey] = []
    marks: list[BatchMark] = []
    for day in DAYS:
        record = final_message(day, fetched_at=to_ns(FIXED_NOW)).fetch_record
        bars = session_bars(day, schedule, count=3)
        service.bus.request(
            BAR_STORE_BATCH,
            encode(StageBars(SCHEMA_VERSION, "once", day.isoformat(), contract, record, False, list(bars))),
        )
        staged.append(BatchDayKey(contract, day.isoformat()))
        marks.append(BatchMark(contract, day.isoformat(), record))
    payload = service.bus.request(BAR_STORE_BATCH, encode(CommitBatch(SCHEMA_VERSION, "once", staged, marks)))
    assert decode_message(payload, service.writer.reference.registry)
    assert builds == [(TEST_SYMBOL, TEST_EXPIRY)]


def test_unordered_batch_is_stored_in_timestamp_order(config: StorageConfig, service: ServiceBundle) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(DAYS[0], schedule, count=UNORDERED_BARS)
    record = fetch(bars[0].ts, bars[-1].ts + 60_000_000_000)
    unordered = write_message(reversed(bars), record=record)
    payload = service.bus.request("bar_store.write", encode(unordered))
    result = result_from(payload)
    assert result.inserted == UNORDERED_BARS
    assert result_from(service.bus.request("bar_store.write", encode(unordered))).unchanged == UNORDERED_BARS
    manifest = current_files(config.data_dir)
    assert manifest is not None
    times = [row["ts"] for row in table_rows(config.data_dir, TableName.BARS)]
    assert times == sorted(times)
