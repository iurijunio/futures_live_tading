from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from bar_store.status_report import reading
from contracts.bar_store import SCHEMA_VERSION, ContractKey, StatusReport
from contracts.subjects import BAR_STORE_WRITE
from domain.bars import to_ns
from support import (
    TEST_SYMBOL,
    ServiceBundle,
    encode,
    report_from,
    session_bars,
    write_message,
)

DAY = date(2026, 4, 6)
LATER_DAY = date(2027, 4, 5)
EXPIRY = "2026-04"
LATER_EXPIRY = "2027-04"
AS_OF = to_ns(datetime(2026, 4, 20, 12, tzinfo=UTC))


def _status(service: ServiceBundle, expiry: str, day: date) -> object:
    message = StatusReport(
        SCHEMA_VERSION,
        ContractKey(TEST_SYMBOL, expiry),
        day.isoformat(),
        day.isoformat(),
        AS_OF,
    )
    return report_from(service.bus.request("bar_store.status", encode(message)))


def _write(service: ServiceBundle, expiry: str, day: date) -> None:
    schedule = service.writer.reference.calendar_groups["equity_index"]
    bars = session_bars(day, schedule, expiry=expiry, count=2)
    payload = encode(write_message(bars, expiry=expiry))
    service.bus.request(BAR_STORE_WRITE, payload)


def test_cache_keeps_other_years_across_a_commit(
    service: ServiceBundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(service, EXPIRY, DAY)
    calls = 0
    original = reading._read_bar_file

    def counted(connection: object, path: object) -> object:
        nonlocal calls
        calls += 1
        return original(connection, path)

    monkeypatch.setattr(reading, "_read_bar_file", counted)
    first = _status(service, EXPIRY, DAY)
    assert first.days
    assert calls == 1

    _write(service, LATER_EXPIRY, LATER_DAY)
    second = _status(service, EXPIRY, DAY)

    assert second.days == first.days
    assert calls == 1  # the 2026 bar file stayed in cache after the 2027 commit
