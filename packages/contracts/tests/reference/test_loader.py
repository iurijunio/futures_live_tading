from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from contracts.reference import ReferenceDataError, holiday_file, load_reference
from domain.calendar import CalendarStatus


def test_holiday_file_comes_from_the_reference_format() -> None:
    assert holiday_file("equity_index") == "config/market/holidays/equity_index.toml"


EXPECTED_OUTLIER_WINDOW = 60
EXPECTED_GAP_MINUTES = 15
CHECKS = (
    "checks = { outlier_multiple = 10, outlier_window = 60, volume_spike_multiple = 10, "
    'volume_spike_days = 20, stale_minutes = 5, final_day_change_limit = "0.05" }'
)
INSTRUMENTS = f"""schema_version = 1

[[instruments]]
symbol = "TEST"
tick_size = "0.25"
point_value = "2"
calendar_group = "equity_index"
listed_months = [3, 9]
expiry_rule = "third_friday"
expiry_time = "09:30"
expiry_time_checked = true
{CHECKS}

[[instruments]]
symbol = "OTHER"
tick_size = "0.10"
point_value = "10"
calendar_group = "equity_index"
listed_months = [6, 12]
expiry_rule = "third_last_business_day"
expiry_time = "17:00"
expiry_time_checked = false
{CHECKS}
"""
GROUPS = """schema_version = 1

[[calendar_groups]]
name = "equity_index"
timezone = "America/New_York"
open_weekdays = [6, 0, 1, 2, 3]
close_weekdays = [0, 1, 2, 3, 4]
open_time = "18:00"
close_time = "17:00"
break_start = "17:00"
break_end = "18:00"
market_wide_gap_minutes = 15
"""
HOLIDAYS = """schema_version = 1
group = "equity_index"

[[years]]
year = 2026
complete = true

[[holidays]]
date = 2026-01-01
kind = "holiday_closed"
source = "https://example.test/cme"
"""


def write_fixtures(market_dir: Path) -> None:
    (market_dir / "holidays").mkdir(parents=True, exist_ok=True)
    (market_dir / "instruments.toml").write_text(INSTRUMENTS, encoding="utf-8")
    (market_dir / "calendar_groups.toml").write_text(GROUPS, encoding="utf-8")
    (market_dir / "holidays" / "equity_index.toml").write_text(HOLIDAYS, encoding="utf-8")


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_loader_reads_fixture_tables_into_domain_objects(tmp_path: Path) -> None:
    write_fixtures(tmp_path)

    data = load_reference(tmp_path)

    assert data.registry.get("TEST").tick_size == Decimal("0.25")
    assert data.registry.get("OTHER").checks.outlier_window == EXPECTED_OUTLIER_WINDOW
    schedule = data.calendar_groups["equity_index"]
    assert schedule.market_wide_gap_minutes == EXPECTED_GAP_MINUTES
    table = data.holidays["equity_index"]
    assert table.is_complete(2026) is True
    assert table.day_kind(date(2026, 1, 1)) is CalendarStatus.HOLIDAY_CLOSED


def test_instrument_error_names_file_and_row(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    path = tmp_path / "instruments.toml"
    replace_once(path, 'tick_size = "0.25"', 'tick_size = "bad"')

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "instruments.toml" in str(error.value)
    assert "row 1" in str(error.value)


def test_duplicate_instrument_names_the_second_row(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    replace_once(tmp_path / "instruments.toml", 'symbol = "OTHER"', 'symbol = "TEST"')

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "instruments.toml" in str(error.value)
    assert "row 2" in str(error.value)


def test_unknown_expiry_rule_names_file_and_row(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    path = tmp_path / "instruments.toml"
    replace_once(path, 'expiry_rule = "third_friday"', 'expiry_rule = "last_friday"')

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "instruments.toml" in str(error.value)
    assert "row 1" in str(error.value)


def test_group_error_names_file_and_row(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    path = tmp_path / "calendar_groups.toml"
    replace_once(path, "market_wide_gap_minutes = 15", "market_wide_gap_minutes = 0")

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "calendar_groups.toml" in str(error.value)
    assert "row 1" in str(error.value)


def test_holiday_error_names_file_and_row(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    path = tmp_path / "holidays" / "equity_index.toml"
    replace_once(path, 'kind = "holiday_closed"', 'kind = "late_open"')

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "equity_index.toml" in str(error.value)
    assert "row 1" in str(error.value)


def test_missing_holiday_table_names_the_groups_file(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    (tmp_path / "holidays" / "equity_index.toml").unlink()

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "calendar_groups.toml" in str(error.value)
    assert "row 0" in str(error.value)


def test_broken_toml_names_file_and_header_row(tmp_path: Path) -> None:
    write_fixtures(tmp_path)
    (tmp_path / "instruments.toml").write_text("schema_version = 1\n[[instruments]\n", encoding="utf-8")

    with pytest.raises(ReferenceDataError) as error:
        load_reference(tmp_path)

    assert "instruments.toml" in str(error.value)
    assert "row 0" in str(error.value)
