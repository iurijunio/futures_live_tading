from datetime import UTC, date, datetime
from time import perf_counter

import pytest
from domain.bar_status import DayFacts, FetchCoverage, StatusReportInput, status_report
from domain.calendar import HolidayTable, WeeklySchedule, expected_minutes
from domain.expiry import Contract

LIMIT_SECONDS = 2.0
MINIMUM_DAYS = 250
YEAR = 2026


@pytest.mark.slow
def test_year_report_under_two_seconds(
    schedule: WeeklySchedule,
    holidays: HolidayTable,
    contract: Contract,
) -> None:
    days = {}
    first = date(YEAR, 1, 1)
    for offset in range(365):
        day = first.fromordinal(first.toordinal() + offset)
        session = expected_minutes(day, schedule)
        if session:
            days[day] = DayFacts(stored=session, coverage=FetchCoverage(session))
    request = StatusReportInput(
        contract,
        YEAR,
        schedule,
        holidays,
        datetime(YEAR + 1, 1, 2, tzinfo=UTC),
        days,
    )

    began = perf_counter()
    reports = status_report(request)
    elapsed = perf_counter() - began

    print(f"one contract-year: {elapsed:.3f}s")
    assert len(reports) > MINIMUM_DAYS
    assert elapsed < LIMIT_SECONDS
