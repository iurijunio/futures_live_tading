from bisect import bisect_left
from collections import deque
from collections.abc import Mapping, Sequence
from datetime import date

from domain.bar_quality.context import (
    calendar_mismatch_for,
    minute_of_day,
    segment_key,
    trade_day,
)
from domain.bar_quality.models import (
    NS_PER_MINUTE,
    CalendarMismatch,
    FlagResult,
    QualityBar,
    QualityContext,
)
from domain.registry import CheckThresholds

FLAG_ZERO_VOLUME = "zero_volume"
FLAG_SUSPECT = "suspect"
FLAG_OUTLIER = "outlier"
FLAG_VOLUME_SPIKE = "volume_spike"
FLAG_STALE = "stale"
FLAG_CALENDAR_MISMATCH = "calendar_mismatch"

VolumeHistory = Mapping[int, tuple[tuple[date, ...], tuple[int, ...]]]


def flag_batch(
    bars: Sequence[QualityBar],
    context: QualityContext,
    thresholds: CheckThresholds,
) -> tuple[FlagResult, ...]:
    zero = zero_volume(bars)
    suspect_flags = suspect(bars)
    outlier_flags = outlier(bars, context, thresholds)
    spike_flags = volume_spike(bars, context, thresholds)
    stale_flags = stale(bars, context, thresholds)
    mismatches = calendar_mismatch(bars, context)
    named_checks = (
        (FLAG_ZERO_VOLUME, zero),
        (FLAG_SUSPECT, suspect_flags),
        (FLAG_OUTLIER, outlier_flags),
        (FLAG_VOLUME_SPIKE, spike_flags),
        (FLAG_STALE, stale_flags),
        (FLAG_CALENDAR_MISMATCH, tuple(item is not None for item in mismatches)),
    )
    return tuple(
        FlagResult(
            ts=bar.ts,
            flags=tuple(name for name, values in named_checks if values[index]),
            calendar_mismatch=mismatches[index],
        )
        for index, bar in enumerate(bars)
    )


def zero_volume(bars: Sequence[QualityBar]) -> tuple[bool, ...]:
    return tuple(bar.volume == 0 for bar in bars)


def suspect(bars: Sequence[QualityBar]) -> tuple[bool, ...]:
    return tuple(bar.volume == 0 and not _equal_prices(bar) for bar in bars)


def outlier(
    bars: Sequence[QualityBar],
    context: QualityContext,
    thresholds: CheckThresholds,
) -> tuple[bool, ...]:
    window = thresholds.outlier_window
    ranges = deque((bar.high - bar.low for bar in context.prior_bars[-window:]), maxlen=window)
    previous: dict[tuple[object, ...], QualityBar] = {}
    if context.prior_bars:
        last = context.prior_bars[-1]
        previous[segment_key(last.ts, context)] = last
    result: list[bool] = []
    for bar in bars:
        key = segment_key(bar.ts, context)
        earlier = previous.get(key)
        result.append(_is_outlier(bar, earlier, ranges, thresholds))
        ranges.append(bar.high - bar.low)
        previous[key] = bar
    return tuple(result)


def volume_spike(
    bars: Sequence[QualityBar],
    context: QualityContext,
    thresholds: CheckThresholds,
) -> tuple[bool, ...]:
    history = _volume_history(context, bars)
    result: list[bool] = []
    for bar in bars:
        values = _prior_volumes(history, bar.ts, context, thresholds.volume_spike_days)
        flag = bool(values) and _above_median(
            bar.volume,
            doubled_median(values),
            thresholds.volume_spike_multiple,
        )
        result.append(flag)
    return tuple(result)


def stale(
    bars: Sequence[QualityBar],
    context: QualityContext,
    thresholds: CheckThresholds,
) -> tuple[bool, ...]:
    prior_values, prior_ts, run = _initial_stale_run(context)
    result: list[bool] = []
    for bar in bars:
        values = _values(bar)
        continues = (
            bar.volume > 0
            and prior_ts is not None
            and bar.ts - prior_ts == NS_PER_MINUTE
            and values == prior_values
        )
        run = run + 1 if continues else (1 if bar.volume > 0 else 0)
        result.append(run >= thresholds.stale_minutes)
        prior_values = values if bar.volume > 0 else None
        prior_ts = bar.ts
    return tuple(result)


def calendar_mismatch(
    bars: Sequence[QualityBar],
    context: QualityContext,
) -> tuple[CalendarMismatch | None, ...]:
    cache: dict[date, CalendarMismatch | None] = {}
    result: list[CalendarMismatch | None] = []
    for bar in bars:
        day = trade_day(bar.ts, context)
        if day is None:
            result.append(calendar_mismatch_for(bar.ts, context))
            continue
        if day not in cache:
            cache[day] = calendar_mismatch_for(bar.ts, context)
        result.append(cache[day])
    return tuple(result)


def doubled_median(values: Sequence[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return 2 * ordered[middle]
    return ordered[middle - 1] + ordered[middle]


def _is_outlier(
    bar: QualityBar,
    earlier: QualityBar | None,
    ranges: Sequence[int],
    thresholds: CheckThresholds,
) -> bool:
    if earlier is None or not ranges:
        return False
    median = doubled_median(ranges)
    current_range = bar.high - bar.low
    gap = abs(bar.open - earlier.close)
    return _above_median(current_range, median, thresholds.outlier_multiple) or _above_median(
        gap, median, thresholds.outlier_multiple
    )


def _above_median(value: int, doubled: int, multiple: int) -> bool:
    return 2 * value > multiple * doubled


def _equal_prices(bar: QualityBar) -> bool:
    return bar.open == bar.high == bar.low == bar.close


def _values(bar: QualityBar) -> tuple[int, int, int, int, int]:
    return (bar.open, bar.high, bar.low, bar.close, bar.volume)


def _initial_stale_run(context: QualityContext) -> tuple[tuple[int, ...] | None, int | None, int]:
    bars = context.prior_bars
    if not bars:
        return None, None, 0
    last = bars[-1]
    if last.volume <= 0:
        return None, last.ts, 0
    values = _values(last)
    run = 1
    for index in range(len(bars) - 2, -1, -1):
        earlier = bars[index]
        if not stale_run_continues(earlier, bars[index + 1]):
            break
        run += 1
    return values, last.ts, run


def stale_run_continues(bar: QualityBar, later: QualityBar) -> bool:
    return (
        bar.volume > 0
        and later.volume > 0
        and bar.ts + NS_PER_MINUTE == later.ts
        and _values(bar) == _values(later)
    )


def _volume_history(
    context: QualityContext,
    bars: Sequence[QualityBar],
) -> VolumeHistory:
    by_minute: dict[int, dict[date, int]] = {}
    for bar in context.prior_bars:
        _add_volume(by_minute, bar, context)
    for bar in bars:
        _add_volume(by_minute, bar, context)
    return {minute: _history_entry(volumes) for minute, volumes in by_minute.items()}


def _add_volume(
    by_minute: dict[int, dict[date, int]],
    bar: QualityBar,
    context: QualityContext,
) -> None:
    day = trade_day(bar.ts, context)
    if day is not None:
        by_minute.setdefault(minute_of_day(bar.ts), {})[day] = bar.volume


def _history_entry(volumes: Mapping[date, int]) -> tuple[tuple[date, ...], tuple[int, ...]]:
    days = tuple(sorted(volumes))
    return days, tuple(volumes[day] for day in days)


def _prior_volumes(
    history: VolumeHistory,
    ts: int,
    context: QualityContext,
    days: int,
) -> tuple[int, ...]:
    entry = history.get(minute_of_day(ts))
    day = trade_day(ts, context)
    if entry is None or day is None:
        return ()
    dates, volumes = entry
    end = bisect_left(dates, day)
    return volumes[max(0, end - days) : end]
