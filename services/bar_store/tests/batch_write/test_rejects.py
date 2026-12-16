from collections.abc import Callable
from datetime import UTC, datetime

import msgspec
import pytest
from bar_store.config import StorageConfig
from contracts.bar_store import StoreErrorCode, WriteBars, WriteResult
from support import (
    ServiceBundle,
    bar,
    decode,
    encode,
    error_from,
    session_bars,
    storage_snapshot,
    to_ns,
    write_message,
)

DAY = datetime(2026, 4, 8, tzinfo=UTC).date()
CaseFactory = Callable[[ServiceBundle], WriteBars]


def _schedule(service: ServiceBundle) -> object:
    return service.writer.reference.calendar_groups["equity_index"]


def _valid_bar(service: ServiceBundle) -> object:
    return session_bars(DAY, _schedule(service), count=1)[0]


def _cases() -> tuple[tuple[str, StoreErrorCode, str, CaseFactory], ...]:
    def live(service: ServiceBundle) -> WriteBars:
        return write_message([bar(_valid_bar(service).ts, source="live")])

    def missing(service: ServiceBundle) -> WriteBars:
        return msgspec.structs.replace(write_message([_valid_bar(service)]), fetch_record=None)

    def wrong(service: ServiceBundle) -> WriteBars:
        return write_message([bar(_valid_bar(service).ts, expiry="2026-05")])

    def off_grid(service: ServiceBundle) -> WriteBars:
        return write_message([bar(_valid_bar(service).ts, price=1_000_001)])

    def negative(service: ServiceBundle) -> WriteBars:
        return write_message([bar(_valid_bar(service).ts, volume=-1)])

    def duplicate(service: ServiceBundle) -> WriteBars:
        value = _valid_bar(service)
        return write_message([value, value])

    def uneven(service: ServiceBundle) -> WriteBars:
        return write_message([bar(_valid_bar(service).ts + 1)])

    def outside(service: ServiceBundle) -> WriteBars:
        return write_message([bar(to_ns(datetime(2026, 4, 20, 15, tzinfo=UTC)))])

    def unknown(service: ServiceBundle) -> WriteBars:
        return write_message([_valid_bar(service)], symbol="NOPE")

    return (
        ("live", StoreErrorCode.LIVE_BAR, "live_bar", live),
        ("no_fetch", StoreErrorCode.MISSING_FETCH_RECORD, "missing_fetch_record", missing),
        ("wrong_contract", StoreErrorCode.WRONG_CONTRACT, "wrong_contract", wrong),
        ("off_grid", StoreErrorCode.INVALID_BAR, "tick grid", off_grid),
        ("negative", StoreErrorCode.INVALID_BAR, "negative volume", negative),
        ("duplicate", StoreErrorCode.INVALID_BAR, "duplicate", duplicate),
        ("uneven", StoreErrorCode.INVALID_BAR, "whole minute", uneven),
        ("outside_life", StoreErrorCode.OUTSIDE_CONTRACT_LIFE, "outside_contract_life", outside),
        ("unknown", StoreErrorCode.UNKNOWN_CONTRACT, "unknown instrument", unknown),
    )


@pytest.mark.parametrize(
    ("expected_code", "detail", "factory"),
    [(code, text, factory) for _, code, text, factory in _cases()],
    ids=[name for name, _, _, _ in _cases()],
)
def test_rejects_are_typed_and_leave_storage_untouched(
    config: StorageConfig,
    service: ServiceBundle,
    expected_code: StoreErrorCode,
    detail: str,
    factory: CaseFactory,
) -> None:
    before = storage_snapshot(config.data_dir)

    error = error_from(service.bus.request("bar_store.write", encode(factory(service))))

    assert error.code is expected_code
    assert detail in error.detail
    assert storage_snapshot(config.data_dir) == before


def test_bar_outside_contract_life_names_the_contract_bounds(service: ServiceBundle) -> None:
    late = bar(to_ns(datetime(2026, 4, 20, 15, tzinfo=UTC)))

    error = error_from(service.bus.request("bar_store.write", encode(write_message([late]))))

    assert error.code is StoreErrorCode.OUTSIDE_CONTRACT_LIFE
    assert "expiry" in error.detail and "last" in error.detail


def test_bars_months_before_the_expiry_month_are_accepted(service: ServiceBundle) -> None:
    early = bar(to_ns(datetime(2026, 1, 5, 15, tzinfo=UTC)))

    reply = decode(service.bus.request("bar_store.write", encode(write_message([early]))))

    assert isinstance(reply, WriteResult)
    assert reply.inserted == 1
