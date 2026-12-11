from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from domain.bar_status.known_gaps import FinalMark, KnownGap, final_is_active
from domain.bar_status.minute_status import (
    FetchCoverage,
    MinuteStatus,
    MinuteStatusInput,
    StatusRange,
    as_utc,
    intersect_ranges,
    minute_status_ranges,
    unverified_last_day,
)
from domain.calendar import (
    CalendarStatus,
    HolidayTable,
    MinuteRange,
    WeeklySchedule,
    expected_minutes,
)
from domain.expiry import Contract


class DayStatus(StrEnum):
    NOT_LISTED = "not_listed"
    EXPIRED = "expired"
    UNKNOWN_CALENDAR = "unknown_calendar"
    UNVERIFIED_CALENDAR = "unverified_calendar"
    CLOSED = "closed"
    IN_PROGRESS = "in_progress"
    NO_DATA = "no_data"
    PARTIAL = "partial"
    COMPLETE = "complete"
    FINAL = "final"
    FINAL_WITH_GAPS = "final_with_gaps"
    FINAL_NO_DATA = "final_no_data"


class DayKind(StrEnum):
    NORMAL = "normal"
    IRREGULAR = "irregular"


@dataclass(frozen=True, slots=True)
class DayFacts:
    stored: tuple[MinuteRange, ...] = ()
    coverage: FetchCoverage = field(default_factory=FetchCoverage)
    final: FinalMark | None = None
    irregular_reason: str | None = None
    known_gaps: tuple[KnownGap, ...] = ()


@dataclass(frozen=True, slots=True)
class DayStatusInput:
    contract: Contract
    day: date
    schedule: WeeklySchedule
    holidays: HolidayTable
    as_of: datetime
    facts: DayFacts = field(default_factory=DayFacts)


@dataclass(frozen=True, slots=True)
class DayReport:
    day: date
    status: DayStatus
    kind: DayKind
    reason: str | None
    minutes: tuple[StatusRange, ...]


@dataclass(frozen=True, slots=True)
class StatusReportInput:
    contract: Contract
    year: int
    schedule: WeeklySchedule
    holidays: HolidayTable
    as_of: datetime
    days: Mapping[date, DayFacts] = field(default_factory=dict)


def build_day_report(request: DayStatusInput) -> DayReport:
    session = expected_minutes(request.day, request.schedule)
    kind, reason = _kind_and_reason(request)
    minute_request = MinuteStatusInput(
        contract=request.contract,
        day=request.day,
        schedule=request.schedule,
        holidays=request.holidays,
        as_of=request.as_of,
        scope=session_window(session),
        stored=request.facts.stored,
        coverage=request.facts.coverage,
        irregular_reason=reason if kind is DayKind.IRREGULAR else None,
    )
    minutes = minute_status_ranges(minute_request)
    return DayReport(
        day=request.day,
        status=day_status_from_minutes(request, session, minutes),
        kind=kind,
        reason=reason,
        minutes=minutes,
    )


def status_report(request: StatusReportInput) -> tuple[DayReport, ...]:
    reports: list[DayReport] = []
    for day in _trading_days(request.year, request.schedule):
        facts = request.days.get(day, DayFacts())
        reports.append(
            build_day_report(
                DayStatusInput(
                    contract=request.contract,
                    day=day,
                    schedule=request.schedule,
                    holidays=request.holidays,
                    as_of=request.as_of,
                    facts=facts,
                )
            )
        )
    return tuple(reports)


def session_window(session: tuple[MinuteRange, ...]) -> tuple[MinuteRange, ...]:
    if not session:
        return ()
    return (MinuteRange(session[0].start, session[-1].end),)


def _trading_days(year: int, schedule: WeeklySchedule) -> tuple[date, ...]:
    first = date(year, 1, 1)
    last = date(year, 12, 31)
    days = []
    for offset in range((last - first).days + 1):
        day = first.fromordinal(first.toordinal() + offset)
        if expected_minutes(day, schedule):
            days.append(day)
    return tuple(days)


def _kind_and_reason(request: DayStatusInput) -> tuple[DayKind, str | None]:
    calendar_reason = request.holidays.irregular_reason(request.day)
    if calendar_reason is not None:
        return DayKind.IRREGULAR, calendar_reason
    if request.facts.irregular_reason is not None:
        return DayKind.IRREGULAR, request.facts.irregular_reason
    return DayKind.NORMAL, None


def day_status_from_minutes(
    request: DayStatusInput,
    session: tuple[MinuteRange, ...],
    minutes: tuple[StatusRange, ...],
) -> DayStatus:
    early = _life_status(request, session)
    if early is not None:
        return early
    early = _calendar_status(request, session)
    if early is not None:
        return early
    return _closing_status(request, session, minutes)


def _life_status(
    request: DayStatusInput,
    session: tuple[MinuteRange, ...],
) -> DayStatus | None:
    return contract_life_status(request.contract, session)


def contract_life_status(
    contract: Contract,
    session: tuple[MinuteRange, ...],
) -> DayStatus | None:
    """Return the whole-day life status, or None when the contract trades that day."""
    if session and session[-1].end <= contract.first_minute:
        return DayStatus.NOT_LISTED
    if session and session[0].start > contract.last_minute:
        return DayStatus.EXPIRED
    return None


def _calendar_status(
    request: DayStatusInput,
    session: tuple[MinuteRange, ...],
) -> DayStatus | None:
    kind = request.holidays.day_kind(request.day)
    if kind is CalendarStatus.UNKNOWN:
        return DayStatus.UNKNOWN_CALENDAR
    if unverified_last_day(request.contract, request.schedule, request.day):
        return DayStatus.UNVERIFIED_CALENDAR
    if kind is CalendarStatus.HOLIDAY_CLOSED:
        return DayStatus.CLOSED
    if session and as_utc(request.as_of) < session[-1].end:
        return DayStatus.IN_PROGRESS
    return None


def _closing_status(
    request: DayStatusInput,
    session: tuple[MinuteRange, ...],
    minutes: tuple[StatusRange, ...],
) -> DayStatus:
    has_bars = bool(intersect_ranges(request.facts.stored, session))
    has_missing = any(item.status is MinuteStatus.MISSING for item in minutes)
    facts = request.facts
    if final_is_active(
        facts.final,
        facts.known_gaps,
        request.as_of,
        request.contract,
        request.day,
    ):
        if not has_bars:
            return DayStatus.FINAL_NO_DATA
        return DayStatus.FINAL_WITH_GAPS if has_missing else DayStatus.FINAL
    if not has_bars:
        return DayStatus.NO_DATA
    return DayStatus.PARTIAL if has_missing else DayStatus.COMPLETE
