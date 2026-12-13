import json

import pytest
from service_kit.logging import log_event

TRIES = 3


def test_log_event_writes_one_json_line(capsys: pytest.CaptureFixture[str]) -> None:
    log_event("storage_started", generation=1, data_dir="data")

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "storage_started"
    assert record["generation"] == 1
    assert record["data_dir"] == "data"
    assert record["timestamp"].endswith("Z")


def test_log_event_writes_failure_fields(capsys: pytest.CaptureFixture[str]) -> None:
    log_event("fetch_failed", code="request_failed", tries=TRIES)

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event"] == "fetch_failed"
    assert record["code"] == "request_failed"
    assert record["tries"] == TRIES
    assert record["timestamp"].endswith("Z")
