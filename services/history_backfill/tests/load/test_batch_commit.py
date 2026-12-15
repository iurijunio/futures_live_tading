from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest
from backfill_support import NS_PER_MINUTE, TEST_SYMBOL, bar, session_bounds
from contracts.alerts import AlertKind, decode_alert
from contracts.bar_store import SCHEMA_VERSION, CommitBatch, StoreError, StoreErrorCode, encode_message
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.registry import Registry
from domain_bus import contract_for, trading_days
from history_backfill.fetch import FetchOutcome, FetchResult
from load_support import ContractStatuses, LoadBus, SessionFetcher
from test_initial_load import RunOptions, run_load, statuses_for

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
NEWER = "2026-04"
PENDING_COUNTS = (2, 5)
TWO_COMMITS = 2


class DroppingBatchBus(LoadBus):
    """Rejects the first commit as an expired batch, then behaves like LoadBus."""

    def __init__(self, registry: Registry, statuses: ContractStatuses) -> None:
        super().__init__(registry, statuses)
        self.drop_next = True
        self.commit_attempts = 0

    def _commit_batch(self, message: CommitBatch) -> bytes:
        self.commit_attempts += 1
        if self.drop_next:
            self.drop_next = False
            error = StoreError(SCHEMA_VERSION, StoreErrorCode.UNKNOWN_BATCH, "batch expired")
            return encode_message(error, self.registry)
        return super()._commit_batch(message)


def test_unknown_batch_leaves_days_unstored_for_the_next_load(load_reference: ReferenceData) -> None:
    contract = contract_for(load_reference, TEST_SYMBOL, NEWER)
    days = [day for day in trading_days(load_reference, contract) if day >= date(2026, 4, 6)]
    pending = tuple(days[:2])
    statuses = statuses_for(
        load_reference,
        {NEWER: lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL},
    )
    bus = DroppingBatchBus(load_reference.registry, statuses)
    fetcher = SessionFetcher(load_reference)
    options = RunOptions(earliest={TEST_SYMBOL: pending[0]}, fetcher=fetcher, bus=bus)

    run_load(load_reference, statuses, options)

    first_alerts = [decode_alert(payload).kind for _, payload in bus.published]
    assert AlertKind.STORE_UNREACHABLE not in first_alerts
    assert bus.finals == []
    assert bus.commit_attempts == 1
    before = len(fetcher.calls)

    run_load(load_reference, statuses, options)

    assert bus.commit_attempts == TWO_COMMITS
    assert len(fetcher.calls) == before + 1
    assert set(pending) <= {date.fromisoformat(item.trade_date) for item in bus.finals}


def test_commit_count_for_a_month_does_not_depend_on_its_days(
    load_reference: ReferenceData,
) -> None:
    contract = contract_for(load_reference, TEST_SYMBOL, NEWER)
    days = [day for day in trading_days(load_reference, contract) if day >= date(2026, 4, 6)]
    fetcher = SessionFetcher(load_reference)
    for count in PENDING_COUNTS:
        pending = tuple(days[:count])
        bus, _ = run_load(
            load_reference,
            statuses_for(
                load_reference,
                {NEWER: lambda day, wanted=pending: DayStatus.NO_DATA if day in wanted else DayStatus.FINAL},
            ),
            RunOptions(earliest={TEST_SYMBOL: pending[0]}, fetcher=fetcher),
        )
        assert bus.generations == 1
        assert set(pending) <= {date.fromisoformat(item.trade_date) for item in bus.finals}


class ExpiryBarFetcher:
    def __init__(self, reference: ReferenceData, expiry_day: date, late_ts: int) -> None:
        self.reference = reference
        self.expiry_day = expiry_day
        self.late_ts = late_ts
        self.calls = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch_range(symbol, expiry, start, end)

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((expiry, start, end))
        if expiry != NEWER:
            return FetchResult((), FetchOutcome(True, True, True, 1, NOW_NS))
        day_start, _ = session_bounds(self.reference, self.expiry_day)
        bars = [
            bar(day_start, expiry=expiry),
            bar(day_start + NS_PER_MINUTE, expiry=expiry),
            bar(self.late_ts, expiry=expiry),
        ]
        return FetchResult(tuple(bars), FetchOutcome(True, True, True, 1, NOW_NS))


def test_the_expiry_day_is_stored_and_final_after_the_late_bar_is_left_out(
    load_reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    contract = contract_for(load_reference, TEST_SYMBOL, NEWER)
    expiry_day = contract.last_minute.date()
    late_ts = to_ns(contract.last_minute) + NS_PER_MINUTE
    fetcher = ExpiryBarFetcher(load_reference, expiry_day, late_ts)

    bus, _ = run_load(
        load_reference,
        statuses_for(
            load_reference,
            {NEWER: lambda day: DayStatus.NO_DATA if day == expiry_day else DayStatus.FINAL},
        ),
        RunOptions(earliest={TEST_SYMBOL: expiry_day}, fetcher=fetcher),
    )

    written = [item for write in bus.writes for item in write.bars]
    assert written and all(item.ts < late_ts for item in written)
    assert expiry_day.isoformat() in {item.trade_date for item in bus.finals}
    entries = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(
        item["event"] == "bars_left_out"
        and item["count"] == 1
        and item["first_ts"] == late_ts
        and item["trade_date"] == expiry_day.isoformat()
        for item in entries
    )
