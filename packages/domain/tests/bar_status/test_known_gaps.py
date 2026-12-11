from dataclasses import replace
from datetime import timedelta

from domain.bar_status import (
    DayStatus,
    FetchCoverage,
    FinalMark,
    KnownGap,
    build_day_report,
    fill_gaps,
    final_is_active,
    record_gaps,
)
from domain.bar_status.minute_status import MinuteStatus
from domain.calendar import MinuteRange, expected_minutes
from domain.expiry import Contract

MINUTE = timedelta(minutes=1)


def test_record_gaps_keeps_the_range_and_time(
    contract: Contract,
    session: MinuteRange,
) -> None:
    start = session.start
    missing = (MinuteRange(start, start + 2 * MINUTE),)
    recorded_at = start + 3 * MINUTE

    gaps = record_gaps(contract, missing, recorded_at)

    assert gaps == (KnownGap(contract, start, start + 2 * MINUTE, recorded_at),)
    assert gaps[0].filled_at is None


def test_changed_bar_takes_a_final_day_back_to_complete(day_cases: tuple) -> None:
    base = next(item for item in day_cases if item.name == "final").request
    mark = replace(base.facts.final, changed_at=base.as_of + MINUTE)
    as_of = base.as_of + 2 * MINUTE
    report = build_day_report(replace(base, as_of=as_of, facts=replace(base.facts, final=mark)))

    assert report.status is DayStatus.COMPLETE
    assert final_is_active(mark, base.facts.known_gaps, as_of) is False


def test_gap_fill_keeps_the_fill_time_and_reopens_the_day(day_cases: tuple) -> None:
    base = next(item for item in day_cases if item.name == "final_with_gaps").request
    gap = base.facts.known_gaps[0]
    filled_at = base.as_of + MINUTE
    gaps = fill_gaps(base.facts.known_gaps, (gap.range,), filled_at)
    session = expected_minutes(base.day, base.schedule)[0]
    facts = replace(
        base.facts,
        stored=(session,),
        coverage=FetchCoverage((session,)),
        known_gaps=gaps,
    )
    report = build_day_report(replace(base, as_of=filled_at + MINUTE, facts=facts))

    assert gaps[0].filled_at == filled_at
    assert gaps[0].recorded_at == gap.recorded_at
    assert report.status is DayStatus.COMPLETE
    assert not any(item.status is MinuteStatus.MISSING for item in report.minutes)


def test_partial_gap_fill_takes_a_final_day_back_to_partial(day_cases: tuple) -> None:
    base = next(item for item in day_cases if item.name == "final_with_gaps").request
    session = expected_minutes(base.day, base.schedule)[0]
    gap = base.facts.known_gaps[0]
    gaps = fill_gaps(base.facts.known_gaps, (gap.range,), base.as_of + MINUTE)
    stored = (
        gap.range,
        MinuteRange(session.start + 2 * MINUTE, session.end),
    )
    report = build_day_report(
        replace(
            base,
            as_of=base.as_of + 2 * MINUTE,
            facts=replace(
                base.facts,
                stored=stored,
                coverage=FetchCoverage(stored),
                known_gaps=gaps,
            ),
        )
    )

    assert report.status is DayStatus.PARTIAL
    assert gaps[0].filled_at == base.as_of + MINUTE


def test_final_mark_before_the_event_stays_active(known_gap: KnownGap) -> None:
    mark = FinalMark(known_gap.contract, known_gap.recorded_at.date(), known_gap.end)

    assert final_is_active(mark, (known_gap,), mark.marked_at) is True
    assert final_is_active(mark, (), mark.marked_at - MINUTE) is False
