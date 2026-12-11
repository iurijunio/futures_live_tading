from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from domain.bar_quality import (
    QualityBar,
    QualityContext,
    bar_datetime,
    minute_of_day,
    stale_run_continues,
)
from domain.calendar import trading_day

from bar_store.batch_write.models import BarValues, ContractContext

EPOCH_DAY = date(1970, 1, 1).toordinal()
NS_PER_DAY = 86_400_000_000_000


def batch_minutes(batch: Sequence[QualityBar], ctx: ContractContext) -> dict[date, set[int]]:
    resolved: dict[int, date | None] = {}
    minutes: dict[date, set[int]] = defaultdict(set)
    for bar in batch:
        utc_day = bar.ts // NS_PER_DAY
        if utc_day not in resolved:
            moment = bar_datetime(bar.ts)
            resolved[utc_day] = trading_day(moment.astimezone(ctx.schedule.zone), ctx.schedule)
        day = resolved[utc_day]
        if day is not None:
            minutes[day].add(minute_of_day(bar.ts))
    return minutes


def build(
    stored: Sequence[Mapping[str, object]],
    batch: Sequence[QualityBar],
    ctx: ContractContext,
) -> QualityContext:
    checks = ctx.instrument.checks
    bars = sorted((BarValues.from_row(row) for row in stored), key=lambda bar: bar.ts)
    by_day: dict[Any, list[BarValues]] = defaultdict(list)
    for row, bar in zip(stored, bars, strict=True):
        by_day[row["trade_date"]].append(bar)
    selected = _recent_same_minutes(bars, by_day, batch, ctx)
    for bar in bars[-checks.outlier_window :]:
        selected[bar.ts] = bar
    _add_stale_tail(bars, selected, checks.stale_minutes)
    selected_bars = tuple(sorted(selected.values(), key=lambda bar: bar.ts))
    return QualityContext(selected_bars, ctx.schedule, ctx.holidays)


def _recent_same_minutes(
    bars: Sequence[BarValues],
    by_day: Mapping[Any, Sequence[BarValues]],
    batch: Sequence[QualityBar],
    ctx: ContractContext,
) -> dict[int, BarValues]:
    days = sorted(by_day)
    minutes = batch_minutes(batch, ctx)
    selected: dict[int, BarValues] = {}
    for day, wanted in minutes.items():
        end = bisect_left(days, day)
        days_to_keep = ctx.instrument.checks.volume_spike_days
        for kept in days[max(0, end - days_to_keep) : end]:
            for bar in by_day[kept]:
                if minute_of_day(bar.ts) in wanted:
                    selected[bar.ts] = bar
    return selected


def _add_stale_tail(
    bars: Sequence[BarValues],
    selected: dict[int, BarValues],
    stale_minutes: int,
) -> None:
    tail: list[BarValues] = []
    last: BarValues | None = None
    for bar in reversed(bars):
        if last is None or _continues(bar, last):
            tail.append(bar)
            last = bar
        else:
            break
    for bar in tail[: stale_minutes + 1]:
        selected[bar.ts] = bar


def _continues(bar: BarValues, later: BarValues) -> bool:
    return stale_run_continues(bar, later)
