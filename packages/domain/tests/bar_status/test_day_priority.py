from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from domain.bar_status import (
    DayFacts,
    DayStatus,
    DayStatusInput,
    FetchCoverage,
    FinalMark,
    MinuteStatus,
    StatusRange,
    day_status_from_minutes,
)
from domain.calendar import MinuteRange, expected_minutes

MINUTE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class PriorityCase:
    name: str
    request: DayStatusInput
    minutes: tuple[StatusRange, ...]
    expected: DayStatus


def named(day_cases: tuple, name: str) -> DayStatusInput:
    return next(item.request for item in day_cases if item.name == name)


def statuses(*names: MinuteStatus, start: datetime) -> tuple[StatusRange, ...]:
    return tuple(
        StatusRange(name, (MinuteRange(start + index * MINUTE, start + (index + 1) * MINUTE),))
        for index, name in enumerate(names)
    )


def with_bars(request: DayStatusInput, session: MinuteRange) -> DayStatusInput:
    facts = DayFacts(stored=(session,), coverage=FetchCoverage((session,)))
    return replace(request, facts=facts)


def with_final(request: DayStatusInput, session: MinuteRange, future: bool = False) -> DayStatusInput:
    marked_at = session.end + MINUTE if future else session.end
    mark = FinalMark(request.contract, request.day, marked_at)
    return replace(request, facts=replace(request.facts, final=mark))


def _life_calendar_cases(day_cases: tuple, session: MinuteRange) -> tuple[PriorityCase, ...]:
    base = named(day_cases, "no_data")
    unknown = named(day_cases, "unknown_calendar")
    unknown_session = expected_minutes(unknown.day, unknown.schedule)[0]
    both_life = replace(
        base.contract,
        first_minute=session.end,
        last_minute=session.start - MINUTE,
    )
    expired = replace(unknown.contract, last_minute=unknown_session.start - MINUTE)
    unverified = replace(
        unknown.contract,
        last_minute=unknown_session.start + MINUTE,
        last_day_verified=False,
    )
    return (
        PriorityCase(
            "not_listed over expired",
            replace(base, contract=both_life),
            statuses(MinuteStatus.MISSING, start=session.start),
            DayStatus.NOT_LISTED,
        ),
        PriorityCase(
            "expired over unknown_calendar",
            replace(unknown, contract=expired),
            statuses(MinuteStatus.MISSING, start=unknown_session.start),
            DayStatus.EXPIRED,
        ),
        PriorityCase(
            "unknown_calendar over unverified_calendar",
            replace(unknown, contract=unverified),
            statuses(MinuteStatus.MISSING, start=unknown_session.start),
            DayStatus.UNKNOWN_CALENDAR,
        ),
    )


def _calendar_status_cases(day_cases: tuple, session: MinuteRange) -> tuple[PriorityCase, ...]:
    base = named(day_cases, "no_data")
    closed = named(day_cases, "closed")
    closed_session = expected_minutes(closed.day, closed.schedule)[0]
    unverified = replace(
        closed.contract,
        last_minute=closed_session.start + MINUTE,
        last_day_verified=False,
    )
    return (
        PriorityCase(
            "unverified_calendar over closed",
            replace(closed, contract=unverified),
            statuses(MinuteStatus.MISSING, start=closed_session.start),
            DayStatus.UNVERIFIED_CALENDAR,
        ),
        PriorityCase(
            "closed over in_progress",
            replace(closed, as_of=closed_session.start + MINUTE),
            statuses(MinuteStatus.MISSING, start=closed_session.start),
            DayStatus.CLOSED,
        ),
        PriorityCase(
            "in_progress over no_data",
            replace(base, as_of=session.start + MINUTE),
            statuses(MinuteStatus.MISSING, start=session.start),
            DayStatus.IN_PROGRESS,
        ),
    )


def _closing_cases(day_cases: tuple, session: MinuteRange) -> tuple[PriorityCase, ...]:
    base = named(day_cases, "no_data")
    bars = with_bars(base, session)
    return (
        PriorityCase(
            "no_data over partial",
            base,
            statuses(MinuteStatus.BAR, MinuteStatus.MISSING, start=session.start),
            DayStatus.NO_DATA,
        ),
        PriorityCase(
            "partial over complete",
            bars,
            statuses(MinuteStatus.BAR, MinuteStatus.MISSING, start=session.start),
            DayStatus.PARTIAL,
        ),
        PriorityCase(
            "complete over final",
            with_final(bars, session, future=True),
            statuses(MinuteStatus.BAR, start=session.start),
            DayStatus.COMPLETE,
        ),
        PriorityCase(
            "final over final_with_gaps",
            with_final(bars, session),
            statuses(MinuteStatus.BAR, start=session.start),
            DayStatus.FINAL,
        ),
        PriorityCase(
            "final_with_gaps over final_no_data",
            with_final(bars, session),
            statuses(MinuteStatus.BAR, MinuteStatus.MISSING, start=session.start),
            DayStatus.FINAL_WITH_GAPS,
        ),
    )


def _assert_priority(case: PriorityCase) -> None:
    session = expected_minutes(case.request.day, case.request.schedule)
    actual = day_status_from_minutes(case.request, session, case.minutes)
    assert actual is case.expected, case.name


def test_day_priority_calendar_pairs(day_cases: tuple, session: MinuteRange) -> None:
    cases = _life_calendar_cases(day_cases, session) + _calendar_status_cases(day_cases, session)
    for case in cases:
        _assert_priority(case)


def test_day_priority_closing_pairs(day_cases: tuple, session: MinuteRange) -> None:
    for case in _closing_cases(day_cases, session):
        _assert_priority(case)
