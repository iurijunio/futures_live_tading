from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from domain.batch_checks.models import (
    NS_PER_MINUTE,
    Batch,
    BatchBar,
    BatchRejectError,
    FetchRecord,
    RejectCode,
    StoredBar,
)
from domain.calendar import WeeklySchedule, expected_minutes
from domain.expiry import Contract
from domain.registry import Registry

NS_PER_MICROSECOND = 1_000
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
HISTORY_SOURCE = "history"

CHECK_FETCH_RECORD = "missing_fetch_record"
CHECK_WRONG_CONTRACT = "wrong_contract"
CHECK_LIVE_BAR = "live_bar"
CHECK_WHOLE_MINUTE = "whole_minute"
CHECK_DUPLICATE_TS = "duplicate_ts"
CHECK_CONTRACT_LIFE = "outside_contract_life"
CHECK_FINAL_BEFORE_CLOSE = "final_before_close"
CHECK_FINAL_DAY_GUARD = "final_day_guard"


def check_batch(
    batch: Batch,
    registry: Registry,
    final_day_bars: Mapping[int, StoredBar] | None = None,
) -> None:
    check_fetch_record(batch.fetch_record)
    check_contract_identity(batch.contract, batch.bars)
    check_history_source(batch.bars)
    check_whole_minutes(batch.bars)
    check_duplicate_timestamps(batch.bars)
    check_contract_life(batch.contract, batch.bars)
    if final_day_bars is not None:
        limit = registry.get(batch.contract.symbol).checks.final_day_change_limit
        check_final_day_guard(batch.bars, final_day_bars, limit, batch.force)


def check_fetch_record(record: FetchRecord | None) -> None:
    if record is None:
        raise BatchRejectError(
            RejectCode.MISSING_FETCH_RECORD,
            CHECK_FETCH_RECORD,
            "batch has no fetch record",
        )


def check_contract_identity(contract: Contract, bars: Sequence[BatchBar]) -> None:
    expected = (contract.symbol, contract.expiry)
    for bar in bars:
        if (bar.symbol, bar.expiry) != expected:
            raise BatchRejectError(
                RejectCode.WRONG_CONTRACT,
                CHECK_WRONG_CONTRACT,
                f"batch contract {_contract_name(contract)} does not match {bar.symbol} {bar.expiry}",
                bar.ts,
            )


def check_history_source(bars: Sequence[BatchBar]) -> None:
    for bar in bars:
        if bar.source != HISTORY_SOURCE:
            raise BatchRejectError(
                RejectCode.LIVE_BAR,
                CHECK_LIVE_BAR,
                f"bar {bar.ts} has source {bar.source!r}; only history is stored",
                bar.ts,
            )


def check_whole_minutes(bars: Sequence[BatchBar]) -> None:
    for bar in bars:
        if bar.ts % NS_PER_MINUTE != 0:
            raise BatchRejectError(
                RejectCode.INVALID_BAR,
                CHECK_WHOLE_MINUTE,
                f"bar {bar.ts} is not on a whole minute",
                bar.ts,
            )


def check_duplicate_timestamps(bars: Sequence[BatchBar]) -> None:
    seen: set[int] = set()
    for bar in bars:
        if bar.ts in seen:
            raise BatchRejectError(
                RejectCode.INVALID_BAR,
                CHECK_DUPLICATE_TS,
                f"duplicate bar ts {bar.ts} in batch",
                bar.ts,
            )
        seen.add(bar.ts)


def check_contract_life(contract: Contract, bars: Sequence[BatchBar]) -> None:
    first = _to_ns(contract.first_minute)
    last = _to_ns(contract.last_minute)
    for bar in bars:
        if bar.ts < first or bar.ts > last:
            raise BatchRejectError(
                RejectCode.OUTSIDE_CONTRACT_LIFE,
                CHECK_CONTRACT_LIFE,
                f"bar {bar.ts} is outside {_contract_name(contract)} life: "
                f"first {contract.first_minute.isoformat()}, "
                f"last {contract.last_minute.isoformat()}",
                bar.ts,
            )


def check_final_before_close(
    trade_date: date,
    fetched_at: datetime,
    schedule: WeeklySchedule,
) -> None:
    if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
        raise ValueError("fetched_at must be timezone-aware")
    ranges = expected_minutes(trade_date, schedule)
    if not ranges:
        return
    close = ranges[-1].end
    if fetched_at < close:
        raise BatchRejectError(
            RejectCode.FINAL_BEFORE_CLOSE,
            CHECK_FINAL_BEFORE_CLOSE,
            f"fetch {fetched_at.isoformat()} is before the {trade_date.isoformat()} "
            f"close {close.isoformat()}",
        )


def check_final_day_guard(
    bars: Sequence[BatchBar],
    stored: Mapping[int, StoredBar],
    limit: Decimal,
    force: bool = False,
) -> None:
    if force or not stored:
        return
    changed = changed_bar_count(bars, stored)
    if Decimal(changed) > Decimal(len(stored)) * limit:
        raise BatchRejectError(
            RejectCode.FINAL_DAY_GUARD,
            CHECK_FINAL_DAY_GUARD,
            f"{changed} of {len(stored)} stored bars would change; limit is {limit}",
        )


def changed_bar_count(bars: Sequence[BatchBar], stored: Mapping[int, StoredBar]) -> int:
    changed: set[int] = set()
    for bar in bars:
        old = stored.get(bar.ts)
        if old is None:
            continue
        if _values(old) != _values(bar):
            changed.add(bar.ts)
    return len(changed)


def _contract_name(contract: Contract) -> str:
    return f"{contract.symbol} {contract.expiry}"


def _to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


def _values(bar: StoredBar) -> tuple[int, int, int, int, int]:
    return (bar.open, bar.high, bar.low, bar.close, bar.volume)
