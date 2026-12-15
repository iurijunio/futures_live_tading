from datetime import date, timedelta
from pathlib import Path

from contracts.reference import load_reference
from domain.calendar import CalendarStatus

ROOT = Path(__file__).resolve().parents[4]
MARKET_DIR = ROOT / "config" / "market"
HOLIDAY_DIR = MARKET_DIR / "holidays"
MAX_WEEKDAY = 4
MONDAY = 0
THURSDAY = 3
SATURDAY = 5
SUNDAY = 6
JUNETEENTH_FIRST_YEAR = 2022


def test_real_holiday_rows_are_weekdays_and_unique_per_group() -> None:
    data = load_reference(MARKET_DIR)

    for group, table in data.holidays.items():
        seen: set[date] = set()
        for day, row in table.rows.items():
            assert day.weekday() <= MAX_WEEKDAY, f"{group}: {day} is not a weekday"
            assert day not in seen, f"{group}: duplicate {day}"
            assert row.source.startswith("https://"), f"{group}: {day} has no source URL"
            seen.add(day)


def easter_sunday(year: int) -> date:
    golden = year % 19
    century, rest = divmod(year, 100)
    epact = (19 * golden + century - century // 4 - (8 * century + 13) // 25 + 15) % 30
    weekday = (32 + 2 * (century % 4) + 2 * (rest // 4) - epact - rest % 4) % 7
    shift = (golden + 11 * epact + 22 * weekday) // 451
    month, day = divmod(epact + weekday - 7 * shift + 114, 31)
    return date(year, month, day + 1)


def nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def last_weekday(year: int, month: int, weekday: int) -> date:
    end = date(year, month + 1, 1) - timedelta(days=1)
    return end - timedelta(days=(end.weekday() - weekday) % 7)


def observed(day: date) -> date:
    return day + timedelta(days={SATURDAY: -1, SUNDAY: 1}.get(day.weekday(), 0))


def rule_holidays(year: int) -> set[date]:
    days = {
        observed(date(year, 1, 1)),
        nth_weekday(year, 1, MONDAY, 3),
        nth_weekday(year, 2, MONDAY, 3),
        easter_sunday(year) - timedelta(days=2),
        last_weekday(year, 5, MONDAY),
        observed(date(year, 7, 4)),
        nth_weekday(year, 9, MONDAY, 1),
        nth_weekday(year, 11, THURSDAY, 4),
        observed(date(year, 12, 25)),
    }
    if year >= JUNETEENTH_FIRST_YEAR:
        days.add(observed(date(year, 6, 19)))
    return {day for day in days if day.year == year}


def test_complete_years_list_every_rule_holiday() -> None:
    data = load_reference(MARKET_DIR)

    for group, table in data.holidays.items():
        for year in table.complete_years:
            missing = rule_holidays(year) - set(table.rows)
            assert not missing, f"{group}: {year} is complete but lacks {sorted(missing)}"


def test_good_friday_short_sessions_are_early_closes() -> None:
    data = load_reference(MARKET_DIR)
    table = data.holidays["equity_index"]

    for day in (date(2021, 4, 2), date(2023, 4, 7), date(2026, 4, 3)):
        assert table.day_kind(day) is CalendarStatus.EARLY_CLOSE
    for day in (date(2020, 4, 10), date(2022, 12, 26), date(2025, 4, 18)):
        assert table.day_kind(day) is CalendarStatus.HOLIDAY_CLOSED


def test_rule_holidays_match_known_dates() -> None:
    assert easter_sunday(2026) == date(2026, 4, 5)
    assert observed(date(2027, 12, 25)) == date(2027, 12, 24)
    assert date(2025, 6, 19) in rule_holidays(2025)
