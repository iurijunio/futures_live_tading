from pathlib import Path

import pytest
from contracts.bar_store import (
    MESSAGE_TYPES,
    CalendarRow,
    StatusReportResult,
    decode_message,
    encode_message,
)
from domain.registry import Registry

FIXTURE_DIR = Path(__file__).parents[2] / "fixtures" / "bar_store"


@pytest.mark.parametrize("path", sorted(FIXTURE_DIR.glob("*.json")), ids=lambda path: path.stem)
def test_fixture_round_trips(path: Path, registry: Registry) -> None:
    payload = path.read_bytes().strip()
    message = decode_message(payload, registry)
    assert type(message).__struct_config__.tag == path.stem
    assert encode_message(message, registry) == payload


def test_fixture_set_covers_every_message_type() -> None:
    assert {path.stem for path in FIXTURE_DIR.glob("*.json")} == set(MESSAGE_TYPES)


def test_status_fixture_names_the_calendar_row(registry: Registry) -> None:
    payload = (FIXTURE_DIR / "status_report_result.json").read_bytes().strip()
    message = decode_message(payload, registry)

    assert isinstance(message, StatusReportResult)
    assert message.days[0].calendar_row == CalendarRow(
        calendar_file="config/market/holidays/equity_index.toml",
        row_key="2025-01-01",
    )
