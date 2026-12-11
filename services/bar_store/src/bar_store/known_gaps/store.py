from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime

from domain.bar_quality import bar_datetime
from domain.bar_status import KnownGap, fill_gaps, record_gaps
from domain.calendar import MinuteRange, WeeklySchedule
from domain.expiry import Contract


def select(
    rows: Sequence[dict[str, object]],
    contract: Contract,
    day: date | None = None,
    schedule: WeeklySchedule | None = None,
) -> tuple[dict[str, object], ...]:
    result: list[dict[str, object]] = []
    for row in rows:
        if row["symbol"] != contract.symbol or row["expiry"] != contract.expiry:
            continue
        if day is not None and schedule is not None:
            start = row["start"]
            if not isinstance(start, datetime):
                start = bar_datetime(int(start))
            if start.astimezone(schedule.zone).date() != day:
                continue
        result.append(row)
    return tuple(result)


def _moment(value: object) -> datetime:
    return bar_datetime(int(value)) if isinstance(value, int) else value


def to_domain(rows: Sequence[dict[str, object]], contract: Contract) -> tuple[KnownGap, ...]:
    return tuple(
        KnownGap(
            contract=contract,
            start=_moment(row["start"]),
            end=_moment(row["end"]),
            recorded_at=_moment(row["recorded_at"]),
            filled_at=_moment(row["filled_at"]) if row["filled_at"] is not None else None,
        )
        for row in rows
    )


def from_domain(gaps: Sequence[KnownGap]) -> list[dict[str, object]]:
    return [
        {
            "symbol": gap.contract.symbol,
            "expiry": gap.contract.expiry,
            "start": gap.start,
            "end": gap.end,
            "recorded_at": gap.recorded_at,
            "filled_at": gap.filled_at,
        }
        for gap in gaps
    ]


def record(
    rows: list[dict[str, object]],
    contract: Contract,
    missing: Sequence[MinuteRange],
    recorded_at: datetime,
) -> None:
    known = {(row["start"], row["end"]) for row in select(rows, contract)}
    for gap in record_gaps(contract, missing, recorded_at):
        if (gap.start, gap.end) not in known:
            rows.extend(from_domain((gap,)))


def fill(
    rows: list[dict[str, object]],
    contract: Contract,
    inserted: Sequence[MinuteRange],
    filled_at: datetime,
) -> None:
    if not inserted:
        return
    current = to_domain(select(rows, contract), contract)
    updated = fill_gaps(current, inserted, filled_at)
    replacements = from_domain(updated)
    for row in select(rows, contract):
        rows.remove(row)
    rows.extend(replacements)
