from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta

from domain.bar_status import (
    DayFacts,
    DayKind,
    DayStatus,
    FetchCoverage,
    build_day_report,
    fill_gaps,
    record_gaps,
    session_window,
)
from domain.calendar import HolidayTable, MinuteRange, WeeklySchedule, expected_minutes
from domain.expiry import Contract

MINUTE = timedelta(minutes=1)


def test_unknown_calendar_day_is_normal_without_a_reason(day_cases: tuple) -> None:
    case = next(item for item in day_cases if item.name == "unknown_calendar")

    report = build_day_report(case.request)

    assert report.status is DayStatus.UNKNOWN_CALENDAR
    assert report.kind is DayKind.NORMAL
    assert report.reason is None


def test_bar_outside_the_session_is_not_a_day_bar(
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    contract: Contract,
    day_cases: tuple,
) -> None:
    day = date(2026, 1, 5)
    broken = replace(schedule, break_start=time(12, 0), break_end=time(13, 0))
    session = expected_minutes(day, broken)
    break_start = datetime(2026, 1, 5, 17, 30, tzinfo=UTC)
    break_bar = MinuteRange(break_start, break_start + MINUTE)
    facts = DayFacts(stored=(break_bar,), coverage=FetchCoverage(session_window(session)))
    request = replace(
        next(item for item in day_cases if item.name == "no_data").request,
        day=day,
        schedule=broken,
        as_of=session[-1].end,
        facts=facts,
    )

    report = build_day_report(request)

    assert report.status is DayStatus.NO_DATA
    assert any(item.status.value == "bar" for item in report.minutes)


def test_final_mark_is_scoped_to_its_contract_and_day(day_cases: tuple) -> None:
    base = next(item for item in day_cases if item.name == "final_no_data").request
    wrong_day = replace(base.facts.final, trade_date=base.day + timedelta(days=1))
    wrong_contract = replace(
        base.facts.final,
        contract=replace(base.contract, symbol="OTHER"),
    )

    for mark in (wrong_day, wrong_contract):
        facts = replace(base.facts, final=mark)
        report = build_day_report(replace(base, facts=facts))
        assert report.status is DayStatus.NO_DATA


def test_partial_gap_fill_keeps_the_gap_and_the_fill_time_once(contract: Contract) -> None:
    start = datetime(2026, 1, 6, 12, tzinfo=UTC)
    whole = MinuteRange(start, start + 5 * MINUTE)
    gaps = record_gaps(contract, (whole,), start)
    first = start + 10 * MINUTE
    second = start + 20 * MINUTE
    third = start + 30 * MINUTE

    partial = fill_gaps(gaps, (MinuteRange(start, start + 2 * MINUTE),), first)
    complete = fill_gaps(
        partial,
        (MinuteRange(start + 2 * MINUTE, start + 5 * MINUTE),),
        second,
    )
    repeated = fill_gaps(complete, (whole,), third)

    assert partial[0].filled_at is None
    assert partial[0].range == MinuteRange(start + 2 * MINUTE, start + 5 * MINUTE)
    assert all(gap.filled_at == second for gap in complete)
    assert all(gap.filled_at == second for gap in repeated)
