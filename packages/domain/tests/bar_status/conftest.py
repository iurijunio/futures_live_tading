from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta

import pytest
from domain.bar_status import (
    DayFacts,
    DayStatus,
    DayStatusInput,
    FetchCoverage,
    FinalMark,
    KnownGap,
    MinuteStatus,
    MinuteStatusInput,
    record_gaps,
)
from domain.calendar import (
    HolidayKind,
    HolidayRow,
    HolidayTable,
    MinuteRange,
    WeeklySchedule,
    expected_minutes,
)
from domain.expiry import Contract

MINUTE = timedelta(minutes=1)
SOURCE = "https://www.cmegroup.com/tools-information/holiday-calendar.html"
NORMAL_DAY = date(2026, 1, 5)
CLOSED_DAY = date(2026, 1, 1)
EARLY_DAY = date(2026, 11, 27)
UNKNOWN_DAY = date(2025, 1, 2)
NORMAL_MINUTE = datetime(2026, 1, 5, 15, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class MinuteFixture:
    day: date
    minute: datetime
    contract: Contract
    schedule: WeeklySchedule
    holidays: HolidayTable
    as_of: datetime | None = None
    stored: tuple[MinuteRange, ...] = ()
    coverage: FetchCoverage = field(default_factory=FetchCoverage)
    irregular_reason: str | None = None
    scope: tuple[MinuteRange, ...] | None = None


@dataclass(frozen=True, slots=True)
class MinuteCase:
    name: str
    request: MinuteStatusInput
    expected: MinuteStatus


@dataclass(frozen=True, slots=True)
class DayFixture:
    contract: Contract
    day: date
    schedule: WeeklySchedule
    holidays: HolidayTable
    as_of: datetime
    facts: DayFacts = field(default_factory=DayFacts)


@dataclass(frozen=True, slots=True)
class DayCase:
    name: str
    request: DayStatusInput
    expected: DayStatus


@dataclass(frozen=True, slots=True)
class DaySpec:
    contract: Contract
    day: date
    as_of: datetime
    facts: DayFacts = field(default_factory=DayFacts)


MinuteCases = tuple[MinuteCase, ...]
DayCases = tuple[DayCase, ...]
RawMinuteCases = tuple[tuple[str, MinuteFixture, MinuteStatus], ...]
RawDayCases = tuple[tuple[str, DayFixture, DayStatus], ...]


def minute_request(fixture: MinuteFixture) -> MinuteStatusInput:
    minute_range = MinuteRange(fixture.minute, fixture.minute + MINUTE)
    return MinuteStatusInput(
        contract=fixture.contract,
        day=fixture.day,
        schedule=fixture.schedule,
        holidays=fixture.holidays,
        as_of=fixture.as_of or fixture.minute + MINUTE,
        scope=fixture.scope or (minute_range,),
        stored=fixture.stored,
        coverage=fixture.coverage,
        irregular_reason=fixture.irregular_reason,
    )


def day_request(fixture: DayFixture) -> DayStatusInput:
    return DayStatusInput(
        contract=fixture.contract,
        day=fixture.day,
        schedule=fixture.schedule,
        holidays=fixture.holidays,
        as_of=fixture.as_of,
        facts=fixture.facts,
    )


def day_fixture(
    spec: DaySpec,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
) -> DayFixture:
    return DayFixture(
        spec.contract,
        spec.day,
        schedule,
        holidays,
        spec.as_of,
        spec.facts,
    )


@pytest.fixture
def schedule() -> WeeklySchedule:
    return WeeklySchedule(
        timezone="America/New_York",
        open_weekdays=(6, 0, 1, 2, 3),
        close_weekdays=(0, 1, 2, 3, 4),
        open_time=time(18, 0),
        close_time=time(17, 0),
        break_start=time(17, 0),
        break_end=time(18, 0),
        market_wide_gap_minutes=15,
    )


@pytest.fixture
def holidays() -> HolidayTable:
    return HolidayTable(
        group="equity_index",
        complete_years=frozenset({2026}),
        rows={
            CLOSED_DAY: HolidayRow(CLOSED_DAY, HolidayKind.HOLIDAY_CLOSED, SOURCE),
            EARLY_DAY: HolidayRow(EARLY_DAY, HolidayKind.EARLY_CLOSE, SOURCE),
        },
    )


@pytest.fixture
def contract() -> Contract:
    return Contract(
        "TEST",
        "2026-03",
        datetime(2025, 1, 1, tzinfo=UTC),
        datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        True,
    )


@pytest.fixture
def session(schedule: WeeklySchedule) -> MinuteRange:
    return expected_minutes(NORMAL_DAY, schedule)[0]


def _minute_base(
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    contract: Contract,
) -> MinuteFixture:
    return MinuteFixture(NORMAL_DAY, NORMAL_MINUTE, contract, schedule, holidays)


def _minute_calendar_cases(base: MinuteFixture, contract: Contract) -> RawMinuteCases:
    minute_range = MinuteRange(NORMAL_MINUTE, NORMAL_MINUTE + MINUTE)
    unknown_minute = datetime(2025, 1, 2, 15, tzinfo=UTC)
    return (
        ("bar", replace(base, stored=(minute_range,)), MinuteStatus.BAR),
        (
            "not_listed",
            replace(
                base,
                contract=replace(contract, first_minute=NORMAL_MINUTE + MINUTE),
            ),
            MinuteStatus.NOT_LISTED,
        ),
        (
            "expired",
            replace(
                base,
                contract=replace(contract, last_minute=NORMAL_MINUTE - MINUTE),
            ),
            MinuteStatus.EXPIRED,
        ),
        (
            "unknown_calendar",
            replace(base, day=UNKNOWN_DAY, minute=unknown_minute),
            MinuteStatus.UNKNOWN_CALENDAR,
        ),
        (
            "unverified_calendar",
            replace(
                base,
                contract=replace(
                    contract,
                    last_minute=NORMAL_MINUTE,
                    last_day_verified=False,
                ),
            ),
            MinuteStatus.UNVERIFIED_CALENDAR,
        ),
    )


def _minute_report_cases(base: MinuteFixture, contract: Contract) -> RawMinuteCases:
    minute_range = MinuteRange(NORMAL_MINUTE, NORMAL_MINUTE + MINUTE)
    early_minute = datetime(2026, 11, 27, 15, tzinfo=UTC)
    break_schedule = replace(base.schedule, break_start=time(12, 0), break_end=time(13, 0))
    return (
        (
            "outside_session",
            replace(
                base,
                schedule=break_schedule,
                minute=datetime(2026, 1, 5, 17, 30, tzinfo=UTC),
            ),
            MinuteStatus.OUTSIDE_SESSION,
        ),
        (
            "irregular_day",
            replace(
                base,
                day=EARLY_DAY,
                minute=early_minute,
                irregular_reason="early_close",
            ),
            MinuteStatus.IRREGULAR_DAY,
        ),
        ("in_progress", replace(base, as_of=NORMAL_MINUTE), MinuteStatus.IN_PROGRESS),
        (
            "no_bar_reported",
            replace(base, coverage=FetchCoverage((minute_range,))),
            MinuteStatus.NO_BAR_REPORTED,
        ),
        ("missing", base, MinuteStatus.MISSING),
    )


@pytest.fixture
def minute_cases(
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    contract: Contract,
) -> MinuteCases:
    base = _minute_base(schedule, holidays, contract)
    cases = _minute_calendar_cases(base, contract) + _minute_report_cases(base, contract)
    return tuple(MinuteCase(name, minute_request(fixture), expected) for name, fixture, expected in cases)


def _day_life_cases(
    contract: Contract,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    session: MinuteRange,
) -> RawDayCases:
    before = replace(contract, first_minute=session.end)
    after = replace(contract, last_minute=session.start - MINUTE)
    return (
        (
            "not_listed",
            day_fixture(DaySpec(before, NORMAL_DAY, session.end), schedule, holidays),
            DayStatus.NOT_LISTED,
        ),
        (
            "expired",
            day_fixture(DaySpec(after, NORMAL_DAY, session.end), schedule, holidays),
            DayStatus.EXPIRED,
        ),
    )


def _day_calendar_cases(
    contract: Contract,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    session: MinuteRange,
) -> RawDayCases:
    unverified = replace(contract, last_minute=session.end - MINUTE, last_day_verified=False)
    unknown = DaySpec(contract, UNKNOWN_DAY, datetime(2025, 1, 3, tzinfo=UTC))
    closed = DaySpec(contract, CLOSED_DAY, datetime(2026, 1, 2, tzinfo=UTC))
    early = DaySpec(contract, EARLY_DAY, datetime(2026, 11, 28, tzinfo=UTC))
    return (
        ("unknown_calendar", day_fixture(unknown, schedule, holidays), DayStatus.UNKNOWN_CALENDAR),
        (
            "unverified_calendar",
            day_fixture(DaySpec(unverified, NORMAL_DAY, session.end), schedule, holidays),
            DayStatus.UNVERIFIED_CALENDAR,
        ),
        ("closed", day_fixture(closed, schedule, holidays), DayStatus.CLOSED),
        ("early_close", day_fixture(early, schedule, holidays), DayStatus.NO_DATA),
    )


def _day_state_cases(
    contract: Contract,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    session: MinuteRange,
) -> RawDayCases:
    minute_range = MinuteRange(session.start, session.start + MINUTE)
    partial = DayFacts(stored=(minute_range,), coverage=FetchCoverage((minute_range,)))
    complete = DayFacts(stored=(session,), coverage=FetchCoverage((session,)))
    progress = DaySpec(contract, NORMAL_DAY, session.end - MINUTE)
    empty = DaySpec(contract, NORMAL_DAY, session.end)
    partial_spec = DaySpec(contract, NORMAL_DAY, session.end, partial)
    complete_spec = DaySpec(contract, NORMAL_DAY, session.end, complete)
    return (
        ("in_progress", day_fixture(progress, schedule, holidays), DayStatus.IN_PROGRESS),
        ("no_data", day_fixture(empty, schedule, holidays), DayStatus.NO_DATA),
        ("partial", day_fixture(partial_spec, schedule, holidays), DayStatus.PARTIAL),
        ("complete", day_fixture(complete_spec, schedule, holidays), DayStatus.COMPLETE),
    )


def _day_final_cases(
    contract: Contract,
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    session: MinuteRange,
) -> RawDayCases:
    minute_range = MinuteRange(session.start, session.start + MINUTE)
    mark = FinalMark(contract, NORMAL_DAY, session.end)
    gaps = record_gaps(contract, (minute_range,), session.end)
    full = DayFacts(stored=(session,), coverage=FetchCoverage((session,)), final=mark)
    with_gaps = DayFacts(
        stored=(minute_range,),
        coverage=FetchCoverage((minute_range,)),
        final=mark,
        known_gaps=gaps,
    )
    full_spec = DaySpec(contract, NORMAL_DAY, session.end, full)
    gap_spec = DaySpec(contract, NORMAL_DAY, session.end, with_gaps)
    empty_spec = DaySpec(contract, NORMAL_DAY, session.end, DayFacts(final=mark))
    return (
        ("final", day_fixture(full_spec, schedule, holidays), DayStatus.FINAL),
        ("final_with_gaps", day_fixture(gap_spec, schedule, holidays), DayStatus.FINAL_WITH_GAPS),
        ("final_no_data", day_fixture(empty_spec, schedule, holidays), DayStatus.FINAL_NO_DATA),
    )


@pytest.fixture
def day_cases(
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    contract: Contract,
    session: MinuteRange,
) -> DayCases:
    cases = (
        _day_life_cases(contract, schedule, holidays, session)
        + _day_calendar_cases(contract, schedule, holidays, session)
        + _day_state_cases(contract, schedule, holidays, session)
        + _day_final_cases(contract, schedule, holidays, session)
    )
    return tuple(DayCase(name, day_request(fixture), expected) for name, fixture, expected in cases)


@pytest.fixture
def known_gap(contract: Contract) -> KnownGap:
    return KnownGap(
        contract,
        NORMAL_MINUTE,
        NORMAL_MINUTE + MINUTE,
        NORMAL_MINUTE + MINUTE,
    )
