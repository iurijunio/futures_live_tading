from collections.abc import Mapping
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, NoReturn

from contracts.reference.format import SCHEMA_VERSION


class ReferenceDataError(ValueError):
    def __init__(self, path: Path, row: int, detail: str) -> None:
        self.path = path
        self.row = row
        super().__init__(f"{path}: row {row}: {detail}")


def fail(path: Path, row: int, detail: str) -> NoReturn:
    raise ReferenceDataError(path, row, detail)


def require(table: Mapping[str, Any], key: str, path: Path, row: int) -> Any:
    try:
        return table[key]
    except KeyError as exc:
        raise ReferenceDataError(path, row, f"missing {key!r}") from exc


def as_table(value: Any, path: Path, row: int) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ReferenceDataError(path, row, "expected a table")
    return value


def as_array(value: Any, path: Path, row: int) -> list[Any]:
    if not isinstance(value, list):
        raise ReferenceDataError(path, row, "expected an array of rows")
    return value


def as_text(value: Any, path: Path, row: int) -> str:
    if not isinstance(value, str) or not value:
        raise ReferenceDataError(path, row, "expected a non-empty string")
    return value


def as_integer(value: Any, path: Path, row: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReferenceDataError(path, row, "expected an integer")
    return value


def as_decimal(value: Any, path: Path, row: int) -> Decimal:
    text = as_text(value, path, row)
    try:
        result = Decimal(text)
    except InvalidOperation as exc:
        raise ReferenceDataError(path, row, f"invalid decimal {text!r}") from exc
    if not result.is_finite():
        raise ReferenceDataError(path, row, f"invalid decimal {text!r}")
    return result


def as_boolean(value: Any, path: Path, row: int) -> bool:
    if not isinstance(value, bool):
        raise ReferenceDataError(path, row, "expected a boolean")
    return value


def as_clock(value: Any, path: Path, row: int) -> time:
    text = as_text(value, path, row)
    try:
        result = time.fromisoformat(text)
    except ValueError as exc:
        raise ReferenceDataError(path, row, f"invalid time {text!r}") from exc
    if result.tzinfo is not None:
        raise ReferenceDataError(path, row, "time must not carry a timezone")
    return result


def as_day(value: Any, path: Path, row: int) -> date:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ReferenceDataError(path, row, "expected a date")
    return value


def as_text_list(value: Any, path: Path, row: int) -> tuple[str, ...]:
    return tuple(as_text(item, path, row) for item in as_array(value, path, row))


def as_integer_list(value: Any, path: Path, row: int) -> tuple[int, ...]:
    return tuple(as_integer(item, path, row) for item in as_array(value, path, row))


def check_schema(document: Mapping[str, Any], path: Path) -> None:
    version = as_integer(require(document, "schema_version", path, 0), path, 0)
    if version != SCHEMA_VERSION:
        raise ReferenceDataError(path, 0, f"unsupported schema_version {version}")
