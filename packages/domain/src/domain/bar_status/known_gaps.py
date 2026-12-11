from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime

from domain.bar_status.minute_status import as_utc, normalize_ranges, subtract_ranges
from domain.calendar import MinuteRange
from domain.expiry import Contract


@dataclass(frozen=True, slots=True)
class FinalMark:
    contract: Contract
    trade_date: date
    marked_at: datetime
    changed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class KnownGap:
    contract: Contract
    start: datetime
    end: datetime
    recorded_at: datetime
    filled_at: datetime | None = None

    @property
    def range(self) -> MinuteRange:
        return MinuteRange(self.start, self.end)


def record_gaps(
    contract: Contract,
    missing: Sequence[MinuteRange],
    recorded_at: datetime,
) -> tuple[KnownGap, ...]:
    return tuple(KnownGap(contract, item.start, item.end, recorded_at) for item in normalize_ranges(missing))


def fill_gaps(
    gaps: Sequence[KnownGap],
    filled: Sequence[MinuteRange],
    filled_at: datetime,
) -> tuple[KnownGap, ...]:
    ranges = normalize_ranges(filled)
    result: list[KnownGap] = []
    for gap in gaps:
        if gap.filled_at is not None:
            result.append(gap)
            continue
        remaining = subtract_ranges((gap.range,), ranges)
        if not remaining:
            result.append(replace(gap, filled_at=filled_at))
            continue
        result.extend(replace(gap, start=item.start, end=item.end) for item in remaining)
    return tuple(result)


def final_is_active(
    mark: FinalMark | None,
    gaps: Sequence[KnownGap],
    as_of: datetime,
    contract: Contract | None = None,
    trade_date: date | None = None,
) -> bool:
    if mark is None or as_utc(mark.marked_at) > as_utc(as_of):
        return False
    if contract is not None and mark.contract != contract:
        return False
    if trade_date is not None and mark.trade_date != trade_date:
        return False
    if mark.changed_at is not None and _after_mark(mark.marked_at, mark.changed_at, as_of):
        return False
    return not any(
        gap.filled_at is not None and _after_mark(mark.marked_at, gap.filled_at, as_of) for gap in gaps
    )


def _after_mark(marked_at: datetime, event_at: datetime, as_of: datetime) -> bool:
    return as_utc(marked_at) < as_utc(event_at) <= as_utc(as_of)
