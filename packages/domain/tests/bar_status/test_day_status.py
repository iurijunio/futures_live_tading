from dataclasses import replace
from datetime import timedelta

from domain.bar_status import (
    DayFacts,
    DayKind,
    DayStatus,
    DayStatusInput,
    FetchCoverage,
    build_day_report,
)
from domain.bar_status.minute_status import MinuteStatus
from domain.calendar import MinuteRange, expected_minutes

MINUTE = timedelta(minutes=1)


def test_every_day_status_has_a_fixture(day_cases: tuple) -> None:
    assert {case.expected for case in day_cases} == set(DayStatus)

    for case in day_cases:
        report = build_day_report(case.request)
        assert report.status is case.expected, case.name
        assert report.day == case.request.day


def test_day_report_carries_kind_reason_and_minute_ranges(day_cases: tuple) -> None:
    reports = {case.name: build_day_report(case.request) for case in day_cases}

    assert reports["complete"].kind is DayKind.NORMAL
    assert reports["complete"].reason is None
    assert reports["closed"].kind is DayKind.IRREGULAR
    assert reports["closed"].reason == "holiday_closed"
    assert reports["early_close"].status is DayStatus.NO_DATA
    assert reports["early_close"].kind is DayKind.IRREGULAR
    assert reports["early_close"].reason == "early_close"
    assert {item.status for item in reports["early_close"].minutes} == {MinuteStatus.IRREGULAR_DAY}
    assert reports["in_progress"].minutes[0].status is MinuteStatus.IN_PROGRESS
    assert {item.status for item in reports["final_with_gaps"].minutes} == {
        MinuteStatus.BAR,
        MinuteStatus.MISSING,
    }


def test_late_open_stays_normal_and_reported(day_cases: tuple) -> None:
    case = next(item for item in day_cases if item.name == "complete")
    session = expected_minutes(case.request.day, case.request.schedule)[0]
    late = MinuteRange(session.start + 60 * MINUTE, session.end)
    facts = DayFacts(stored=(late,), coverage=FetchCoverage((session,)))
    request = DayStatusInput(
        contract=case.request.contract,
        day=case.request.day,
        schedule=case.request.schedule,
        holidays=case.request.holidays,
        as_of=case.request.as_of,
        facts=facts,
    )

    report = build_day_report(request)

    assert report.kind is DayKind.NORMAL
    assert report.status is DayStatus.COMPLETE
    assert {item.status: item.ranges for item in report.minutes} == {
        MinuteStatus.BAR: (late,),
        MinuteStatus.NO_BAR_REPORTED: (MinuteRange(session.start, late.start),),
    }


def test_market_wide_gap_day_has_no_missing_minutes(day_cases: tuple) -> None:
    base = next(item for item in day_cases if item.name == "no_data").request
    report = build_day_report(replace(base, facts=replace(base.facts, irregular_reason="market_wide_gap")))

    assert report.kind is DayKind.IRREGULAR
    assert report.reason == "market_wide_gap"
    assert report.status is DayStatus.NO_DATA
    assert {item.status for item in report.minutes} == {MinuteStatus.IRREGULAR_DAY}


def test_day_priority_puts_calendar_before_holes(day_cases: tuple) -> None:
    by_name = {case.name: case.request for case in day_cases}
    unknown = by_name["unknown_calendar"]
    closed = by_name["closed"]
    progress = by_name["in_progress"]
    no_data = by_name["no_data"]

    unknown_listed = replace(
        unknown,
        contract=replace(
            unknown.contract,
            first_minute=unknown.as_of,
        ),
    )
    closed_in_progress = replace(closed, as_of=closed.as_of - MINUTE)
    partial_in_progress = replace(
        no_data,
        as_of=progress.as_of,
        facts=replace(no_data.facts, irregular_reason="market_wide_gap"),
    )

    assert build_day_report(unknown_listed).status is DayStatus.NOT_LISTED
    assert build_day_report(closed_in_progress).status is DayStatus.CLOSED
    assert build_day_report(partial_in_progress).status is DayStatus.IN_PROGRESS


def test_no_holes_are_claimed_on_unknown_or_unverified_days(day_cases: tuple) -> None:
    by_name = {case.name: case.request for case in day_cases}

    for name in ("unknown_calendar", "unverified_calendar", "closed"):
        report = build_day_report(by_name[name])
        assert not any(item.status is MinuteStatus.MISSING for item in report.minutes)


def test_contract_life_uses_the_whole_day(day_cases: tuple, session: MinuteRange) -> None:
    base = next(item for item in day_cases if item.name == "complete").request
    before = replace(base.contract, first_minute=session.end)
    after = replace(base.contract, last_minute=session.start - MINUTE)

    assert build_day_report(replace(base, contract=before)).status is DayStatus.NOT_LISTED
    assert build_day_report(replace(base, contract=after)).status is DayStatus.EXPIRED
