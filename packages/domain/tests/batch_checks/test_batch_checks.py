from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from domain.batch_checks import (
    Batch,
    BatchRejectError,
    RejectCode,
    check_batch,
    check_final_before_close,
    check_final_day_guard,
)
from domain.calendar import WeeklySchedule, expected_minutes
from domain.expiry import Contract
from domain.registry import Registry

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
STEP = 60_000_000_000
STORED_COUNT = 100
CHANGED_ALLOWED = 4
CHANGED_REJECTED = 6
FORCED_CHANGES = 20


def to_ns(value: datetime) -> int:
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND


def test_missing_fetch_record_is_rejected(contract: Contract, make_bar: Callable[..., object]) -> None:
    ts = to_ns(contract.first_minute)

    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, (make_bar(ts),), None), Registry({}))

    assert error.value.code is RejectCode.MISSING_FETCH_RECORD
    assert error.value.check == "missing_fetch_record"


def test_live_bar_is_rejected(
    contract: Contract,
    make_bar: Callable[..., object],
    fetch_record: object,
    registry: Registry,
) -> None:
    ts = to_ns(contract.first_minute)

    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, (make_bar(ts, source="live"),), fetch_record), registry)

    assert error.value.code is RejectCode.LIVE_BAR
    assert error.value.check == "live_bar"
    assert error.value.bar_ts == ts


def test_bar_of_another_contract_is_rejected(
    contract: Contract,
    make_bar: Callable[..., object],
    fetch_record: object,
    registry: Registry,
) -> None:
    ts = to_ns(contract.first_minute)

    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, (make_bar(ts, symbol="OTHER"),), fetch_record), registry)

    assert error.value.code is RejectCode.WRONG_CONTRACT
    assert error.value.check == "wrong_contract"
    assert "TEST 2027-03" in error.value.detail
    assert "OTHER 2027-03" in error.value.detail


def test_off_minute_timestamp_is_rejected(
    contract: Contract,
    make_bar: Callable[..., object],
    fetch_record: object,
    registry: Registry,
) -> None:
    ts = to_ns(contract.first_minute) + 1

    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, (make_bar(ts),), fetch_record), registry)

    assert error.value.code is RejectCode.INVALID_BAR
    assert error.value.check == "whole_minute"
    assert error.value.bar_ts == ts


def test_duplicate_timestamp_in_batch_is_rejected(
    contract: Contract,
    make_bar: Callable[..., object],
    fetch_record: object,
    registry: Registry,
) -> None:
    ts = to_ns(contract.first_minute)

    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, (make_bar(ts), make_bar(ts)), fetch_record), registry)

    assert error.value.code is RejectCode.INVALID_BAR
    assert error.value.check == "duplicate_ts"
    assert error.value.bar_ts == ts


@pytest.mark.parametrize("side", ["before", "after"])
def test_contract_life_error_names_the_contract_and_boundaries(
    side: str,
    contract: Contract,
    make_bar: Callable[..., object],
    fetch_record: object,
    registry: Registry,
) -> None:
    offset = -STEP if side == "before" else STEP
    boundary = contract.first_minute if side == "before" else contract.last_minute
    ts = to_ns(boundary) + offset

    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, (make_bar(ts),), fetch_record), registry)

    assert error.value.code is RejectCode.OUTSIDE_CONTRACT_LIFE
    assert error.value.check == "outside_contract_life"
    assert error.value.bar_ts == ts
    assert "TEST 2027-03" in error.value.detail
    assert contract.first_minute.isoformat() in error.value.detail
    assert contract.last_minute.isoformat() in error.value.detail


def test_final_mark_before_close_is_rejected(schedule: WeeklySchedule) -> None:
    day = date(2027, 3, 8)
    close = expected_minutes(day, schedule)[-1].end

    with pytest.raises(BatchRejectError) as error:
        check_final_before_close(day, close - timedelta(minutes=1), schedule)

    assert error.value.code is RejectCode.FINAL_BEFORE_CLOSE
    assert error.value.check == "final_before_close"
    assert close.isoformat() in error.value.detail
    check_final_before_close(day, close + timedelta(seconds=1), schedule)


def test_final_day_guard_counts_changed_bars_only(
    contract: Contract,
    registry: Registry,
    make_bar: Callable[..., object],
    make_series: Callable[[int, int], tuple[object, ...]],
    fetch_record: object,
) -> None:
    start_ts = to_ns(contract.first_minute)
    stored_bars = make_series(STORED_COUNT, start_ts)
    stored = {bar.ts: bar for bar in stored_bars}
    unchanged = stored_bars[CHANGED_ALLOWED:]
    changed = tuple(replace(bar, volume=bar.volume + 1) for bar in stored_bars[:CHANGED_ALLOWED])
    gap_fills = tuple(make_bar(start_ts + (STORED_COUNT + index) * STEP) for index in range(10))
    limit = registry.get("TEST").checks.final_day_change_limit

    check_final_day_guard(changed + unchanged + gap_fills, stored, limit)

    too_many = tuple(replace(bar, volume=bar.volume + 1) for bar in stored_bars[:CHANGED_REJECTED])
    remainder = stored_bars[CHANGED_REJECTED:]
    with pytest.raises(BatchRejectError) as error:
        check_batch(Batch(contract, too_many + remainder, fetch_record), registry, stored)

    assert error.value.code is RejectCode.FINAL_DAY_GUARD
    assert error.value.check == "final_day_guard"
    assert f"{CHANGED_REJECTED} of {STORED_COUNT}" in error.value.detail


def test_force_bypasses_the_final_day_guard(
    contract: Contract,
    make_bar: Callable[..., object],
    make_series: Callable[[int, int], tuple[object, ...]],
    fetch_record: object,
    registry: Registry,
) -> None:
    start_ts = to_ns(contract.first_minute)
    stored_bars = make_series(STORED_COUNT, start_ts)
    stored = {bar.ts: bar for bar in stored_bars}
    changed = tuple(replace(bar, volume=bar.volume + 1) for bar in stored_bars[:FORCED_CHANGES])

    check_batch(Batch(contract, changed, fetch_record, force=True), registry, stored)
