import asyncio
import sys
from datetime import timedelta

import pytest
from bridge_client import BridgeClient, FakeBridge, FakeConfig
from sample_data import EXPIRY, MINUTE_NS, START_NS, SYMBOL, client_config, make_bar

from scripts.bridge_check import data
from scripts.bridge_check.runner import ITEMS, Reporter, fake_config
from scripts.check_bridge import parse_args
from scripts.check_static import findings, oversized_functions

SESSION_OPEN_HOUR = 18
LAST_BREAK_HOUR = 16
ROLL_BARS = 120
MIN_FAKE_BARS = 1000
LIVE_BARS = 3
EXPECTED_CHUNKS = 2


def test_expiry_and_marks_are_derived_from_the_day() -> None:
    day = data.last_completed_session()
    expiry = data.front_expiry(day)
    check_data = data.build(day, SYMBOL, expiry, day - timedelta(days=40))

    assert expiry in {
        f"{day.year:04d}-03",
        f"{day.year:04d}-06",
        f"{day.year:04d}-09",
        f"{day.year:04d}-12",
    } or expiry.startswith(f"{day.year + 1:04d}-")
    assert {bar.expiry for bar in check_data.bars} == {expiry, check_data.other_expiry}
    assert check_data.other_day < day
    assert check_data.session_open.astimezone(data.NEW_YORK).hour == SESSION_OPEN_HOUR
    assert check_data.last_break.astimezone(data.NEW_YORK).hour == LAST_BREAK_HOUR
    assert check_data.roll_start is not None and check_data.roll_end is not None
    assert len(check_data.expected_roll) == ROLL_BARS


def test_reporter_reports_every_item_and_skips_do_not_fail() -> None:
    reporter = Reporter()
    reporter.add("authentication", True, "ok")

    assert set(reporter.results) == set(ITEMS)
    assert reporter.report() is True
    assert reporter.results["chunked_history"].status == "SKIP"


def test_fake_check_data_has_chunkable_history_and_live_bars() -> None:
    check_data = data.build(data.last_completed_session(), SYMBOL, EXPIRY)

    assert len(check_data.bars) > MIN_FAKE_BARS
    assert len(check_data.live) == LIVE_BARS
    assert fake_config("test-token", check_data).history is not None


def test_repository_has_no_static_path_or_calendar_literals() -> None:
    assert findings() == ()


def test_repository_has_no_oversized_functions() -> None:
    assert oversized_functions() == ()


def test_symbol_argument_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["check_bridge.py", "--fake"])

    with pytest.raises(SystemExit):
        parse_args()


def test_symbol_argument_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["check_bridge.py", "--fake", "--symbol", SYMBOL])

    assert parse_args().symbol == SYMBOL


def test_client_exposes_history_chunk_count() -> None:
    async def scenario() -> None:
        bars = tuple(make_bar(START_NS + index * MINUTE_NS) for index in range(MIN_FAKE_BARS + 1))
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): bars}))
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            result = await client.history(SYMBOL, EXPIRY, START_NS, START_NS + len(bars) * MINUTE_NS)
            assert len(result) == len(bars)
            assert client.last_history_chunk_count == EXPECTED_CHUNKS
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())
