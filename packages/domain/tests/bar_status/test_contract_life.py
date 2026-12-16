from dataclasses import replace
from datetime import timedelta

from domain.bar_status import DayStatus, contract_life_status
from domain.calendar import MinuteRange, expected_minutes

MINUTE = timedelta(minutes=1)


def test_contract_life_status_covers_inside_and_after(day_cases: tuple, session: MinuteRange) -> None:
    base = next(item for item in day_cases if item.name == "complete").request
    inside = contract_life_status(base.contract, (session,))
    after = contract_life_status(
        replace(base.contract, last_minute=session.start - MINUTE),
        (session,),
    )

    assert inside is None
    assert after is DayStatus.EXPIRED


def test_contract_life_status_matches_the_day_report(day_cases: tuple) -> None:
    for case in day_cases:
        session = expected_minutes(case.request.day, case.request.schedule)
        status = contract_life_status(case.request.contract, session)
        if case.expected is DayStatus.EXPIRED:
            assert status is case.expected, case.name
        else:
            assert status is None, case.name
