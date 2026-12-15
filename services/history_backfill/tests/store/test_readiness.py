from __future__ import annotations

import asyncio
import json

import pytest
from history_backfill.config import RetryConfig
from history_backfill.store import StoreUnreachableError
from history_backfill.store.readiness import WaitContext, WaitResult, wait_for_dependency, wait_schedule
from nats.errors import NoRespondersError

RETRY = RetryConfig(first_wait=0.5, factor=2.0, tries=3)
FAILURES_BEFORE_ANSWER = 5
ANSWER_ATTEMPT = FAILURES_BEFORE_ANSWER + 1
STOP_AFTER_CHECKS = 2


def test_wait_schedule_follows_retry_and_keeps_the_longest_wait() -> None:
    assert wait_schedule(RETRY) == [0.5, 1.0, 2.0]


def test_wait_logs_each_try_and_alerts_once(capsys: pytest.CaptureFixture[str]) -> None:
    sleeps: list[float] = []
    alerts: list[str] = []
    attempts = 0

    async def probe() -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= FAILURES_BEFORE_ANSWER:
            cause = NoRespondersError("nats: no responders available for request")
            raise StoreUnreachableError(str(cause)) from cause

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async def on_first_failure(detail: str) -> None:
        alerts.append(detail)

    context = WaitContext(RETRY, sleep, lambda: False, on_first_failure)
    result = asyncio.run(wait_for_dependency(probe, context))

    assert result is WaitResult.ANSWERED
    assert sleeps == [0.5, 1.0, 2.0, 2.0, 2.0]
    assert len(alerts) == 1
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    failures = [line for line in lines if line["event"] == "store_not_answering"]
    assert [line["attempt"] for line in failures] == [1, 2, 3, 4, 5]
    assert [line["wait_seconds"] for line in failures] == [0.5, 1.0, 2.0, 2.0, 2.0]
    assert any(line["event"] == "store_answering" and line["attempt"] == ANSWER_ATTEMPT for line in lines)


def test_unexpected_error_is_logged_with_traceback_and_not_retried(
    capsys: pytest.CaptureFixture[str],
) -> None:
    attempts = 0
    sleeps: list[float] = []
    alerts: list[str] = []
    stop_checks = [0]

    async def probe() -> None:
        nonlocal attempts
        attempts += 1
        raise ValueError("bad probe")

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async def on_first_failure(detail: str) -> None:
        alerts.append(detail)

    def stop() -> bool:
        stop_checks[0] += 1
        return stop_checks[0] > STOP_AFTER_CHECKS

    context = WaitContext(RETRY, sleep, stop, on_first_failure)
    result = asyncio.run(wait_for_dependency(probe, context))

    assert result is WaitResult.FATAL
    assert attempts == 1
    assert sleeps == []
    assert alerts == []
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    unexpected = [line for line in lines if line["event"] == "unexpected_error"]
    assert len(unexpected) == 1
    assert unexpected[0]["where"] == "store_wait"
    assert "Traceback (most recent call last)" in unexpected[0]["traceback"]
    assert "ValueError: bad probe" in unexpected[0]["traceback"]


def test_wait_stops_when_the_service_stops() -> None:
    async def probe() -> None:
        cause = TimeoutError("nats request timed out")
        raise StoreUnreachableError(str(cause)) from cause

    async def sleep(seconds: float) -> None:
        return None

    async def on_first_failure(detail: str) -> None:
        return None

    stops = [0, 0]

    def stop() -> bool:
        stops[0] += 1
        return stops[0] > 1

    context = WaitContext(RETRY, sleep, stop, on_first_failure)
    result = asyncio.run(wait_for_dependency(probe, context))

    assert result is WaitResult.STOPPED
    assert stops[0] == STOP_AFTER_CHECKS


def test_fatal_callback_stops_the_wait_without_a_sleep() -> None:
    sleeps: list[float] = []

    async def probe() -> None:
        raise ValueError("setup fault")

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async def on_first_failure(detail: str) -> None:
        return None

    async def fatal(exc: Exception) -> bool:
        return isinstance(exc, ValueError)

    context = WaitContext(RETRY, sleep, lambda: False, on_first_failure, on_fatal=fatal)
    result = asyncio.run(wait_for_dependency(probe, context))

    assert result is WaitResult.FATAL
    assert sleeps == []
