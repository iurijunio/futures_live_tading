import json

import pytest
from bar_store.logging import log_event


def test_log_event_writes_one_json_line(capsys: pytest.CaptureFixture[str]) -> None:
    log_event("storage_started", generation=1, data_dir="data")

    line = capsys.readouterr().out.splitlines()
    assert len(line) == 1
    record = json.loads(line[0])
    assert record["event"] == "storage_started"
    assert record["generation"] == 1
    assert record["data_dir"] == "data"
    assert record["timestamp"].endswith("Z")
