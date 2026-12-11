import tomllib
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from domain.calendar import HolidayKind, HolidayRow, HolidayTable, WeeklySchedule
from domain.expiry import RULES
from domain.registry import CheckThresholds, Instrument, Registry

from contracts.reference.format import (
    GROUPS_FILE,
    HOLIDAY_FOLDER,
    INSTRUMENTS_FILE,
    ReferenceData,
)
from contracts.reference.validation import (
    ReferenceDataError,
    as_array,
    as_boolean,
    as_clock,
    as_day,
    as_decimal,
    as_integer,
    as_integer_list,
    as_table,
    as_text,
    check_schema,
    fail,
    require,
)

MAX_MONTH = 12
MAX_WEEKDAY = 6
CHECK_NAMES = (
    "outlier_multiple",
    "outlier_window",
    "volume_spike_multiple",
    "volume_spike_days",
    "stale_minutes",
    "final_day_change_limit",
)


def load_reference(market_dir: Path) -> ReferenceData:
    groups_path = market_dir / GROUPS_FILE
    groups = _load_groups(groups_path)
    registry = _load_instruments(market_dir / INSTRUMENTS_FILE, groups)
    holidays = _load_holidays(market_dir / HOLIDAY_FOLDER, groups, groups_path)
    return ReferenceData(registry=registry, calendar_groups=groups, holidays=holidays)


def _read(path: Path) -> Mapping[str, Any]:
    try:
        with path.open("rb") as handle:
            document = tomllib.load(handle)
    except OSError as exc:
        raise ReferenceDataError(path, 0, f"cannot read file: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ReferenceDataError(path, 0, f"invalid TOML: {exc}") from exc
    return as_table(document, path, 0)


def _load_instruments(
    path: Path,
    groups: Mapping[str, WeeklySchedule],
) -> Registry:
    document = _read(path)
    check_schema(document, path)
    instruments: dict[str, Instrument] = {}
    for index, raw in enumerate(as_array(require(document, "instruments", path, 0), path, 0), 1):
        row = as_table(raw, path, index)
        symbol = as_text(require(row, "symbol", path, index), path, index)
        group = as_text(require(row, "calendar_group", path, index), path, index)
        if group not in groups:
            fail(path, index, f"unknown calendar group {group!r}")
        if symbol in instruments:
            fail(path, index, f"duplicate symbol {symbol!r}")
        instruments[symbol] = _instrument(row, path, index, group)
    if not instruments:
        fail(path, 0, "no instruments")
    return Registry(instruments)


def _instrument(row: Mapping[str, Any], path: Path, index: int, group: str) -> Instrument:
    months = as_integer_list(require(row, "listed_months", path, index), path, index)
    if any(month < 1 or month > MAX_MONTH for month in months) or len(set(months)) != len(months):
        fail(path, index, "listed_months must be unique months 1-12")
    checked = as_boolean(require(row, "expiry_time_checked", path, index), path, index)
    rule = as_text(require(row, "expiry_rule", path, index), path, index)
    if rule not in RULES:
        fail(path, index, f"unknown expiry rule {rule!r}")
    return Instrument(
        symbol=as_text(require(row, "symbol", path, index), path, index),
        tick_size=as_decimal(require(row, "tick_size", path, index), path, index),
        point_value=as_decimal(require(row, "point_value", path, index), path, index),
        calendar_group=group,
        listed_months=months,
        expiry_rule=rule,
        expiry_time=as_clock(require(row, "expiry_time", path, index), path, index),
        expiry_time_checked=checked,
        checks=_load_checks(require(row, "checks", path, index), path, index),
    )


def _load_checks(value: Any, path: Path, row: int) -> CheckThresholds:
    table = as_table(value, path, row)
    values: dict[str, Any] = {}
    for name in CHECK_NAMES:
        raw = require(table, name, path, row)
        values[name] = (
            as_decimal(raw, path, row) if name == "final_day_change_limit" else as_integer(raw, path, row)
        )
        if values[name] <= 0 or (name == "final_day_change_limit" and values[name] > 1):
            fail(path, row, f"invalid {name}")
    return CheckThresholds(**values)


def _load_groups(path: Path) -> dict[str, WeeklySchedule]:
    document = _read(path)
    check_schema(document, path)
    groups: dict[str, WeeklySchedule] = {}
    for index, raw in enumerate(as_array(require(document, "calendar_groups", path, 0), path, 0), 1):
        row = as_table(raw, path, index)
        name = as_text(require(row, "name", path, index), path, index)
        if name in groups:
            fail(path, index, f"duplicate calendar group {name!r}")
        groups[name] = _schedule(row, path, index)
    if not groups:
        fail(path, 0, "no calendar groups")
    return groups


def _schedule(row: Mapping[str, Any], path: Path, index: int) -> WeeklySchedule:
    zone = as_text(require(row, "timezone", path, index), path, index)
    try:
        ZoneInfo(zone)
    except ZoneInfoNotFoundError as exc:
        raise ReferenceDataError(path, index, f"unknown timezone {zone!r}") from exc
    open_days = as_integer_list(require(row, "open_weekdays", path, index), path, index)
    close_days = as_integer_list(require(row, "close_weekdays", path, index), path, index)
    if any(day < 0 or day > MAX_WEEKDAY for day in open_days + close_days):
        fail(path, index, "weekdays must be 0-6")
    gap = as_integer(require(row, "market_wide_gap_minutes", path, index), path, index)
    if gap <= 0:
        fail(path, index, "market_wide_gap_minutes must be positive")
    return WeeklySchedule(
        timezone=zone,
        open_weekdays=open_days,
        close_weekdays=close_days,
        open_time=as_clock(require(row, "open_time", path, index), path, index),
        close_time=as_clock(require(row, "close_time", path, index), path, index),
        break_start=as_clock(require(row, "break_start", path, index), path, index),
        break_end=as_clock(require(row, "break_end", path, index), path, index),
        market_wide_gap_minutes=gap,
    )


def _load_holidays(
    folder: Path,
    groups: Mapping[str, WeeklySchedule],
    groups_path: Path,
) -> dict[str, HolidayTable]:
    tables: dict[str, HolidayTable] = {}
    for path in sorted(folder.glob("*.toml")):
        document = _read(path)
        check_schema(document, path)
        group = as_text(require(document, "group", path, 0), path, 0)
        if group not in groups:
            raise ReferenceDataError(path, 0, f"unknown calendar group {group!r}")
        if group in tables:
            raise ReferenceDataError(path, 0, f"duplicate holiday table for {group!r}")
        years = _load_years(require(document, "years", path, 0), path)
        tables[group] = HolidayTable(
            group=group,
            complete_years=frozenset(year for year, done in years.items() if done),
            rows=_load_rows(require(document, "holidays", path, 0), path, years),
        )
    for group in groups:
        if group not in tables:
            raise ReferenceDataError(groups_path, 0, f"missing holiday table for {group!r}")
    return tables


def _load_years(value: Any, path: Path) -> dict[int, bool]:
    years: dict[int, bool] = {}
    for index, raw in enumerate(as_array(value, path, 0), 1):
        row = as_table(raw, path, index)
        year = as_integer(require(row, "year", path, index), path, index)
        complete = as_boolean(require(row, "complete", path, index), path, index)
        if year in years:
            fail(path, index, f"duplicate year {year}")
        years[year] = complete
    return years


def _load_rows(value: Any, path: Path, years: Mapping[int, bool]) -> dict[date, HolidayRow]:
    rows: dict[date, HolidayRow] = {}
    for index, raw in enumerate(as_array(value, path, 0), 1):
        row = as_table(raw, path, index)
        day = as_day(require(row, "date", path, index), path, index)
        if day.year not in years:
            fail(path, index, f"undeclared year {day.year}")
        if day in rows:
            fail(path, index, f"duplicate date {day}")
        raw_kind = as_text(require(row, "kind", path, index), path, index)
        try:
            kind = HolidayKind(raw_kind)
        except ValueError as exc:
            raise ReferenceDataError(path, index, f"invalid holiday kind {raw_kind!r}") from exc
        source = as_text(require(row, "source", path, index), path, index)
        if not source.startswith(("http://", "https://")):
            fail(path, index, "source must be an HTTP URL")
        rows[day] = HolidayRow(day, kind, source)
    return rows
