from dataclasses import replace
from datetime import UTC, datetime, timedelta

from domain.bar_status import (
    MINUTE_STATUS_PRIORITY,
    FetchCoverage,
    MinuteStatus,
    MinuteStatusInput,
    StatusRange,
    minute_status_ranges,
    normalize_ranges,
    subtract_ranges,
)
from domain.calendar import MinuteRange

MINUTE = timedelta(minutes=1)


def statuses(result: tuple[StatusRange, ...]) -> dict[MinuteStatus, tuple[MinuteRange, ...]]:
    return {item.status: item.ranges for item in result}


def test_every_minute_status_has_a_fixture(minute_cases: tuple) -> None:
    assert {case.name for case in minute_cases} == {status.value for status in MinuteStatus}

    for case in minute_cases:
        result = minute_status_ranges(case.request)
        assert statuses(result).get(case.expected), case.name


def test_minute_status_priority_life(minute_cases: tuple) -> None:
    by_name = {case.name: case.request for case in minute_cases}
    missing: MinuteStatusInput = by_name["missing"]
    minute_range = MinuteRange(missing.scope[0].start, missing.scope[0].end)
    unknown: MinuteStatusInput = by_name["unknown_calendar"]
    unknown_start = unknown.scope[0].start
    bar_first = replace(
        missing,
        stored=(minute_range,),
        coverage=FetchCoverage((minute_range,)),
        as_of=minute_range.start,
        irregular_reason="early_close",
    )
    listed_first = replace(
        unknown,
        contract=replace(unknown.contract, first_minute=unknown_start + MINUTE),
    )
    expired_first = replace(
        unknown,
        contract=replace(unknown.contract, last_minute=unknown_start - MINUTE),
    )

    assert _only_status(bar_first) is MinuteStatus.BAR
    assert _only_status(listed_first) is MinuteStatus.NOT_LISTED
    assert _only_status(expired_first) is MinuteStatus.EXPIRED


def test_minute_status_priority_calendar(minute_cases: tuple) -> None:
    by_name = {case.name: case.request for case in minute_cases}
    minute_range = by_name["missing"].scope[0]
    unknown: MinuteStatusInput = by_name["unknown_calendar"]
    outside: MinuteStatusInput = by_name["outside_session"]
    unknown_first = replace(
        unknown,
        contract=replace(
            unknown.contract,
            last_minute=unknown.scope[0].start,
            last_day_verified=False,
        ),
        irregular_reason="early_close",
    )
    unverified_first = replace(
        outside,
        contract=replace(
            outside.contract,
            last_minute=minute_range.start + 180 * MINUTE,
            last_day_verified=False,
        ),
        irregular_reason="early_close",
    )
    outside_first = replace(outside, irregular_reason="early_close")

    assert _only_status(unknown_first) is MinuteStatus.UNKNOWN_CALENDAR
    assert _only_status(unverified_first) is MinuteStatus.UNVERIFIED_CALENDAR
    assert _only_status(outside_first) is MinuteStatus.OUTSIDE_SESSION


def test_minute_status_priority_coverage(minute_cases: tuple) -> None:
    by_name = {case.name: case.request for case in minute_cases}
    irregular = by_name["irregular_day"]
    irregular_first = replace(irregular, as_of=irregular.scope[0].start)

    assert _only_status(irregular_first) is MinuteStatus.IRREGULAR_DAY
    assert _only_status(by_name["in_progress"]) is MinuteStatus.IN_PROGRESS
    assert _only_status(by_name["no_bar_reported"]) is MinuteStatus.NO_BAR_REPORTED
    assert MINUTE_STATUS_PRIORITY[0] is MinuteStatus.BAR
    assert MINUTE_STATUS_PRIORITY[-1] is MinuteStatus.MISSING


def test_ranges_are_merged_before_statuses_are_assigned() -> None:
    start = datetime(2026, 1, 5, tzinfo=UTC)
    first = MinuteRange(start, start + 2 * MINUTE)
    second = MinuteRange(start + 2 * MINUTE, start + 3 * MINUTE)

    assert normalize_ranges((first, second)) == (MinuteRange(start, start + 3 * MINUTE),)
    assert subtract_ranges((MinuteRange(start, start + 3 * MINUTE),), (second,)) == (first,)


def _only_status(request: MinuteStatusInput) -> MinuteStatus:
    result = minute_status_ranges(request)
    assert len(result) == 1
    return result[0].status
