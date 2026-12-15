from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from contracts.bar_store import FetchRecord
from domain.bar_quality import bar_datetime
from domain.bar_status import FetchCoverage
from domain.calendar import MinuteRange, WeeklySchedule, expected_minutes
from domain.expiry import Contract

from bar_store.batch_write.models import FetchTime


def row(contract: Contract, record: FetchRecord) -> dict[str, object]:
    return {
        "symbol": contract.symbol,
        "expiry": contract.expiry,
        "caller": record.caller,
        "requested_start": record.requested_start,
        "requested_end": record.requested_end,
        "connection": record.connection,
        "connected_before": record.connected_before,
        "connected_after": record.connected_after,
        "complete": record.complete,
        "fetched_at": record.fetched_at,
    }


def append(
    rows: list[dict[str, object]],
    contract: Contract,
    record: FetchRecord,
) -> None:
    rows.append(row(contract, record))


def coverage(
    rows: Sequence[dict[str, object]],
    contract: Contract,
    day: date,
    schedule: WeeklySchedule,
) -> FetchCoverage:
    ranges: list[MinuteRange] = []
    session = expected_minutes(day, schedule)
    for row in rows:
        if row["symbol"] != contract.symbol or row["expiry"] != contract.expiry:
            continue
        if not row["complete"] or not row["connected_before"] or not row["connected_after"]:
            continue
        start = bar_datetime(int(row["requested_start"]))
        end = bar_datetime(int(row["requested_end"]))
        if any(item.start < end and item.end > start for item in session):
            ranges.append(MinuteRange(start, end))
    return FetchCoverage(tuple(ranges))


def fetch_time(record: FetchRecord) -> FetchTime:
    return FetchTime(bar_datetime(record.fetched_at))
