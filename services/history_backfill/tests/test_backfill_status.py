from __future__ import annotations

import asyncio
import socket
import time
from datetime import date
from pathlib import Path

import pytest
from backfill_support import FIXED_NS, TEST_EXPIRY, TEST_SYMBOL, FakeBus, status_day, status_result
from contracts.bar_store import decode_message
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from nats.errors import Error as NatsError

from scripts.backfill_status import CONNECT_TIMEOUT, parse_args, run

FIRST = date(2026, 4, 1)
MIDDLE = date(2026, 4, 2)
LAST = date(2026, 4, 3)
NATS_DOWN_EXIT = 2


class ScriptBus(FakeBus):
    async def connect(self, **_options: object) -> None:
        return None

    async def close(self) -> None:
        return None


class DownBus(ScriptBus):
    async def connect(self, **_options: object) -> None:
        raise NatsError("no NATS servers available")


def arguments() -> list[str]:
    return [
        "--symbol",
        TEST_SYMBOL,
        "--expiry",
        TEST_EXPIRY,
        "--from",
        FIRST.isoformat(),
        "--to",
        LAST.isoformat(),
    ]


def test_status_script_prints_each_day_across_pages(
    reference: ReferenceData,
    market_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bus = ScriptBus(reference.registry)
    bus.reply_with(
        status_result([status_day(FIRST, DayStatus.FINAL), status_day(MIDDLE, DayStatus.PARTIAL)]),
        status_result([status_day(LAST, DayStatus.FINAL_NO_DATA)]),
    )

    result = asyncio.run(
        run(
            parse_args(arguments()),
            bus_factory=lambda _url, _timeout: bus,
            market_dir=market_dir,
            clock=lambda: FIXED_NS,
        )
    )

    assert result == 0
    assert capsys.readouterr().out.splitlines() == [
        "2026-04-01 final",
        "2026-04-02 partial",
        "2026-04-03 final_no_data",
    ]
    requests = [decode_message(payload, reference.registry) for _subject, payload in bus.requests]
    assert [item.first_trade_date for item in requests] == ["2026-04-01", "2026-04-03"]
    assert all(
        item.contract.symbol == TEST_SYMBOL
        and item.contract.expiry == TEST_EXPIRY
        and item.last_trade_date == LAST.isoformat()
        for item in requests
    )


def test_status_script_reports_nats_down(
    reference: ReferenceData,
    market_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bus = DownBus(reference.registry)

    result = asyncio.run(
        run(
            parse_args(arguments()),
            bus_factory=lambda _url, _timeout: bus,
            market_dir=market_dir,
            clock=lambda: FIXED_NS,
        )
    )

    assert result == NATS_DOWN_EXIT
    assert "NATS is unreachable" in capsys.readouterr().err


def test_status_script_exits_quickly_on_a_dead_nats_endpoint(
    market_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    args = parse_args([*arguments(), "--nats-url", f"nats://127.0.0.1:{port}"])
    started = time.monotonic()

    result = asyncio.run(run(args, market_dir=market_dir))

    assert result == NATS_DOWN_EXIT
    assert time.monotonic() - started < CONNECT_TIMEOUT + 3
    error = capsys.readouterr().err
    assert "NATS is unreachable" in error
    assert "nats: encountered error" not in error
