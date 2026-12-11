import tomllib
from datetime import date
from pathlib import Path

from contracts.reference import load_reference

ROOT = Path(__file__).resolve().parents[4]
MARKET_DIR = ROOT / "config" / "market"
HOLIDAY_DIR = MARKET_DIR / "holidays"
MAX_WEEKDAY = 4


def test_real_holiday_rows_are_weekdays_and_unique_per_group() -> None:
    data = load_reference(MARKET_DIR)

    for group, table in data.holidays.items():
        seen: set[date] = set()
        for day, row in table.rows.items():
            assert day.weekday() <= MAX_WEEKDAY, f"{group}: {day} is not a weekday"
            assert day not in seen, f"{group}: duplicate {day}"
            assert row.source.startswith("https://"), f"{group}: {day} has no source URL"
            seen.add(day)


def test_real_declared_years_stay_incomplete_and_fully_sourced() -> None:
    for path in sorted(HOLIDAY_DIR.glob("*.toml")):
        with path.open("rb") as handle:
            document = tomllib.load(handle)
        rows = document["holidays"]
        assert all(row.get("source") for row in rows), f"{path.name}: a holiday row has no source"

        for declared in document["years"]:
            year = declared["year"]
            year_rows = [row for row in rows if row["date"].year == year]
            if declared["complete"]:
                assert year_rows and all(row.get("source") for row in year_rows), (
                    f"{path.name}: year {year} is not fully sourced"
                )
            assert declared["complete"] is False, f"{path.name}: year {year} must stay incomplete"
