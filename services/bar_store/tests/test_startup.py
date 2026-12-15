import re
from pathlib import Path

import pytest
from bar_store.main import run
from support import make_market


def test_broken_reference_row_stops_start(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    market = make_market(tmp_path / "market")
    instruments = market / "instruments.toml"
    instruments.write_text(
        instruments.read_text(encoding="utf-8").replace(
            'tick_size = "0.25"', 'tick_size = "not-a-decimal"', 1
        ),
        encoding="utf-8",
    )
    config_path = tmp_path / "bar_store.toml"
    config_path.write_text(
        '[storage]\ndata_dir = "data"\nstaged_batch_timeout_seconds = 300.0\n'
        '[bus]\nnats_url = "nats://127.0.0.1:4222"\n',
        encoding="utf-8",
    )
    called = False

    def bus_factory(handlers: object, url: str) -> object:
        nonlocal called
        called = True
        raise AssertionError("the bus must not start")

    assert run(config_path, market, bus_factory=bus_factory) == 1
    assert not called
    output = capsys.readouterr().out
    assert "instruments.toml" in output
    assert "row 1" in output


def test_broken_holiday_row_stops_start(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    market = make_market(tmp_path / "market")
    holidays = market / "holidays" / "equity_index.toml"
    holidays.write_text(
        holidays.read_text(encoding="utf-8").replace('kind = "holiday_closed"', 'kind = "not_a_kind"', 1),
        encoding="utf-8",
    )
    config_path = tmp_path / "bar_store.toml"
    config_path.write_text(
        '[storage]\ndata_dir = "data"\nstaged_batch_timeout_seconds = 300.0\n'
        '[bus]\nnats_url = "nats://127.0.0.1:4222"\n',
        encoding="utf-8",
    )

    def bus_factory(handlers: object, url: str) -> object:
        raise AssertionError("the bus must not start")

    assert run(config_path, market, bus_factory=bus_factory) == 1
    output = capsys.readouterr().out
    assert "equity_index.toml" in output
    assert re.search(r"row \d+", output)
