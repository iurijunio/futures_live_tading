from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from contracts.bar_files import TableName
from contracts.bar_store import CalendarMismatch as MessageCalendarMismatch
from contracts.bar_store import FetchRecord
from contracts.bars import BarMessage
from contracts.reference import holiday_file
from domain.bar_quality import FLAG_CALENDAR_MISMATCH, bar_datetime
from domain.calendar import MinuteRange, trading_day

from bar_store import corrections
from bar_store.batch_write.models import BarValues, ContractContext
from bar_store.batch_write.state import BarIndex, StateUpdates

FLAG_NAMES = (
    "zero_volume",
    "suspect",
    "outlier",
    "volume_spike",
    "stale",
    FLAG_CALENDAR_MISMATCH,
    "corrected",
)


@dataclass(slots=True)
class WritePlan:
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(FLAG_NAMES, 0))
    day_flags: dict[date, dict[str, int]] = field(default_factory=dict)
    mismatches: list[MessageCalendarMismatch] = field(default_factory=list)
    day_mismatches: dict[date, list[MessageCalendarMismatch]] = field(default_factory=dict)
    days: dict[date, dict[str, int | None]] = field(default_factory=dict)
    inserted: dict[int, MinuteRange] = field(default_factory=dict)
    inserted_by_day: dict[date, list[MinuteRange]] = field(default_factory=dict)
    changed_days: set[date] = field(default_factory=set)
    updates: StateUpdates = field(default_factory=StateUpdates)


@dataclass(frozen=True, slots=True)
class BatchRecord:
    ctx: ContractContext
    record: FetchRecord | None
    forced: bool
    began: int
    now: datetime


@dataclass(frozen=True, slots=True)
class ApplyRequest:
    ctx: ContractContext
    bar: BarMessage
    flags: tuple[str, ...]
    mismatch: object
    now: datetime
    day: date


@dataclass(frozen=True, slots=True)
class CountRequest:
    ctx: ContractContext
    bar: BarMessage
    flags: list[str]
    mismatch: object
    operation: str
    day: date


def apply_one(
    request: ApplyRequest,
    index: BarIndex,
    updates: StateUpdates,
    plan: WritePlan,
) -> None:
    ctx, bar = request.ctx, request.bar
    old = index.get(bar.ts)
    values = BarValues.from_message(bar)
    operation: Literal["inserted", "corrected", "unchanged"]
    if old is None:
        operation = "inserted"
    elif same_values(old, values):
        operation = "unchanged"
    else:
        operation = "corrected"
    day = request.day
    if operation == "unchanged":
        unchanged = CountRequest(ctx, bar, [], None, "unchanged", day)
        count(plan, unchanged)
        return
    assigned = list(request.flags)
    if operation == "corrected":
        log = updates.appended.setdefault(TableName.CORRECTIONS, [])
        corrections.append(log, ctx.contract, old, values, request.now)
        assigned.append("corrected")
    updates.add_bar(bar_row(bar, assigned, request.now, day))
    count(plan, CountRequest(ctx, bar, assigned, request.mismatch, operation, day))


def count(plan: WritePlan, request: CountRequest) -> None:
    ctx, bar, flags = request.ctx, request.bar, request.flags
    day_flags = plan.day_flags.setdefault(request.day, dict.fromkeys(FLAG_NAMES, 0))
    for flag in flags:
        if flag in plan.counts:
            plan.counts[flag] += 1
            day_flags[flag] += 1
    if request.mismatch is not None:
        row = str(getattr(request.mismatch, "row_key", request.mismatch))
        mismatch = MessageCalendarMismatch(
            ts=bar.ts,
            calendar_file=holiday_file(ctx.holidays.group),
            row_key=row,
        )
        plan.mismatches.append(mismatch)
        plan.day_mismatches.setdefault(request.day, []).append(mismatch)
    counts: dict[str, int | None] = plan.days.setdefault(
        request.day,
        {
            "inserted": 0,
            "corrected": 0,
            "unchanged": 0,
            "flagged": 0,
            "first_ts": None,
            "last_ts": None,
        },
    )
    counts[request.operation] = int(counts[request.operation]) + 1
    if flags:
        counts["flagged"] = int(counts["flagged"]) + 1
    counts["first_ts"] = min(int(counts["first_ts"] or bar.ts), bar.ts)
    counts["last_ts"] = max(int(counts["last_ts"] or bar.ts), bar.ts)
    if request.operation != "unchanged":
        plan.changed_days.add(request.day)
        if request.operation == "inserted":
            minute_range = MinuteRange(bar_datetime(bar.ts), bar_datetime(bar.ts) + timedelta(minutes=1))
            plan.inserted[bar.ts] = minute_range
            plan.inserted_by_day.setdefault(request.day, []).append(minute_range)


def add_empty_day(plan: WritePlan, batch: BatchRecord) -> None:
    assert batch.record is not None
    start = bar_datetime(batch.record.requested_start)
    day = trading_day(start, batch.ctx.schedule) or start.date()
    plan.days[day] = {
        "inserted": 0,
        "corrected": 0,
        "unchanged": 0,
        "flagged": 0,
        "first_ts": batch.record.requested_start,
        "last_ts": batch.record.requested_end,
    }


def bar_row(
    bar: BarMessage,
    flags: list[str],
    now: datetime,
    day: date,
) -> dict[str, object]:
    return {
        "symbol": bar.symbol,
        "expiry": bar.expiry,
        "trade_date": day,
        "ts": bar.ts,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
        "flags": flags,
        "written_at": now,
    }


def same_values(old: dict[str, object], new: BarValues) -> bool:
    return BarValues.from_row(old) == new


def trade_date(ts: int, schedule: object) -> date:
    day = trading_day(bar_datetime(ts), schedule)
    return day if day is not None else bar_datetime(ts).date()


def group_by_day(ctx: ContractContext, bars: list[BarMessage]) -> dict[date, tuple[BarMessage, ...]]:
    groups: dict[date, list[BarMessage]] = defaultdict(list)
    for bar in bars:
        groups[trade_date(bar.ts, ctx.schedule)].append(bar)
    return {day: tuple(items) for day, items in groups.items()}
