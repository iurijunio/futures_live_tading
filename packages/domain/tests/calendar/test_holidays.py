from datetime import date

from domain.calendar import CalendarStatus, HolidayKind, HolidayRow, HolidayTable

SOURCE = "https://www.cmegroup.com/tools-information/holiday-calendar.html"
CLOSED = date(2026, 1, 1)
EARLY = date(2026, 11, 27)


def fixture_table() -> HolidayTable:
    return HolidayTable(
        group="equity_index",
        complete_years=frozenset({2026}),
        rows={
            CLOSED: HolidayRow(CLOSED, HolidayKind.HOLIDAY_CLOSED, SOURCE),
            EARLY: HolidayRow(EARLY, HolidayKind.EARLY_CLOSE, SOURCE),
        },
    )


def test_closed_and_early_close_rows_make_the_day_irregular() -> None:
    table = fixture_table()

    assert table.day_kind(CLOSED) is CalendarStatus.HOLIDAY_CLOSED
    assert table.day_kind(EARLY) is CalendarStatus.EARLY_CLOSE
    assert table.irregular_reason(CLOSED) == "holiday_closed"
    assert table.irregular_reason(EARLY) == "early_close"
    assert table.row_for(EARLY).source == SOURCE


def test_normal_day_has_no_irregular_reason() -> None:
    table = fixture_table()

    assert table.day_kind(date(2026, 1, 2)) is CalendarStatus.NORMAL
    assert table.irregular_reason(date(2026, 1, 2)) is None


def test_year_not_declared_complete_has_an_unknown_calendar() -> None:
    table = fixture_table()

    assert table.is_complete(2025) is False
    assert table.day_kind(CLOSED.replace(year=2025)) is CalendarStatus.UNKNOWN
    assert table.irregular_reason(date(2025, 1, 2)) == "unknown_calendar"
