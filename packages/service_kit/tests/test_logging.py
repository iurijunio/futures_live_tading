import json
from datetime import UTC, datetime

import pytest
from service_kit import logging as kit_logging
from service_kit.logging import log_event

TRIES = 3
FIXED_NOW = datetime(2026, 4, 20, 12, 34, 56, tzinfo=UTC)


class FixedClock:
    @staticmethod
    def now(tz: object) -> datetime:
        assert tz is UTC
        return FIXED_NOW


def test_log_event_writes_one_compact_sorted_json_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(kit_logging, "datetime", FixedClock)

    log_event("storage_started", generation=1, data_dir="data")

    assert capsys.readouterr().out == (
        '{"data_dir":"data","event":"storage_started","generation":1,"timestamp":"2026-04-20T12:34:56Z"}\n'
    )


def test_log_event_writes_failure_fields(capsys: pytest.CaptureFixture[str]) -> None:
    log_event("fetch_failed", code="request_failed", tries=TRIES)

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "fetch_failed"
    assert record["code"] == "request_failed"
    assert record["tries"] == TRIES
    assert record["timestamp"].endswith("Z")
