import asyncio
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from backfill_support import FIXED_NS, NS_PER_MINUTE, START_NS, TEST_EXPIRY, TEST_SYMBOL, bar, client_config
from bridge_client import (
    BridgeClient,
    BridgeClientError,
    FakeBridge,
    FakeConfig,
    HistoryBehavior,
)
from bridge_client.events import BridgeErrorEvent
from contracts.bridge import BridgeErrorCode
from contracts.reference import load_reference
from history_backfill.config import RetryConfig
from history_backfill.fetch import DayFetcher, FetchResult

RETRY = RetryConfig(first_wait=0.01, factor=2.0, tries=3)
RECOVERED_TRIES = 2
END_NS = START_NS + 3 * NS_PER_MINUTE
BARS = tuple(bar(START_NS + index * NS_PER_MINUTE) for index in range(3))
PARTIAL_BARS = BARS[:2]


class Waits:
    def __init__(self) -> None:
        self.values: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.values.append(seconds)


class LostOnce:
    def __init__(self, client: BridgeClient) -> None:
        self.client = client
        self.events = client.events
        self.calls = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        self.calls += 1
        if self.calls == 1:
            raise BridgeClientError("bridge connection lost")
        return await self.client.history(symbol, expiry, start, end)  # type: ignore[return-value]


class DisconnectAfter:
    def __init__(self, client: BridgeClient) -> None:
        self.client = client
        self.events = client.events

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> object:
        bars = await self.client.history(symbol, expiry, start, end)
        self.events.put_nowait(BridgeErrorEvent(BridgeErrorCode.DATA_DISCONNECTED, "feed down", None))
        return bars


async def run_fetch(
    market_dir: Path,
    config: FakeConfig,
    *,
    wrap: Callable[[BridgeClient], object] | None = None,
    before: Callable[[BridgeClient], None] | None = None,
    retry: RetryConfig = RETRY,
) -> tuple[FetchResult, FakeBridge, list[float]]:
    config = replace(config, registry=load_reference(market_dir).registry)
    bridge = FakeBridge(config)
    port = await bridge.start()
    client = BridgeClient(client_config(market_dir, port, history_timeout=0.02))
    waits = Waits()
    try:
        await client.connect()
        if before is not None:
            before(client)
        source = client if wrap is None else wrap(client)
        fetcher = DayFetcher(cast(BridgeClient, source), lambda: FIXED_NS, waits.sleep, retry)
        result = await fetcher.fetch(TEST_SYMBOL, TEST_EXPIRY, START_NS, END_NS)
        return result, bridge, waits.values
    finally:
        await client.close()
        await bridge.stop()


def history_config(bars: tuple[object, ...] = BARS, **overrides: object) -> FakeConfig:
    values: dict[str, object] = {"history": {(TEST_SYMBOL, TEST_EXPIRY): bars}}
    values.update(overrides)
    return FakeConfig(**values)  # type: ignore[arg-type]


def test_complete_reply_needs_no_retry(market_dir: Path) -> None:
    async def scenario() -> None:
        result, bridge, waits = await run_fetch(market_dir, history_config())

        assert [bar.ts for bar in result.bars] == [item.ts for item in BARS]
        assert result.outcome.complete
        assert result.outcome.connected
        assert result.outcome.tries == 1
        assert result.outcome.fetched_at == FIXED_NS
        assert waits == []
        assert bridge.history_requests.qsize() == 1

    asyncio.run(scenario())


def test_empty_reply_is_retried_then_reported_complete(market_dir: Path) -> None:
    async def scenario() -> None:
        result, bridge, waits = await run_fetch(market_dir, FakeConfig())

        assert result.bars == ()
        assert result.outcome.complete and result.outcome.connected
        assert result.outcome.tries == RETRY.tries
        assert waits == [RETRY.first_wait, RETRY.first_wait * RETRY.factor]
        assert bridge.history_requests.qsize() == RETRY.tries

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "code",
    [BridgeErrorCode.REQUEST_FAILED, BridgeErrorCode.REQUEST_TIMEOUT, BridgeErrorCode.DATA_DISCONNECTED],
)
def test_bridge_error_codes_are_retried(code: BridgeErrorCode, market_dir: Path) -> None:
    async def scenario() -> None:
        config = FakeConfig(behavior=HistoryBehavior.ERROR, history_error_code=code)
        result, bridge, waits = await run_fetch(market_dir, config)

        assert result.bars == ()
        assert not result.outcome.complete
        assert not result.outcome.connected_before
        assert not result.outcome.connected_after
        assert result.outcome.tries == RETRY.tries
        assert waits == [RETRY.first_wait, RETRY.first_wait * RETRY.factor]
        assert bridge.history_requests.qsize() == RETRY.tries

    asyncio.run(scenario())


def test_missing_end_marker_is_retried(market_dir: Path) -> None:
    async def scenario() -> None:
        config = history_config(bars=BARS[:1], behavior=HistoryBehavior.MISSING_END)
        result, _bridge, waits = await run_fetch(market_dir, config)

        assert not result.outcome.complete
        assert result.outcome.tries == RETRY.tries
        assert waits == [RETRY.first_wait, RETRY.first_wait * RETRY.factor]

    asyncio.run(scenario())


def test_wrong_declared_count_is_retried(market_dir: Path) -> None:
    async def scenario() -> None:
        config = history_config(behavior=HistoryBehavior.WRONG_COUNT)
        result, _bridge, waits = await run_fetch(market_dir, config)

        assert not result.outcome.complete
        assert result.outcome.tries == RETRY.tries
        assert waits == [RETRY.first_wait, RETRY.first_wait * RETRY.factor]

    asyncio.run(scenario())


def test_short_reply_is_retried(market_dir: Path) -> None:
    async def scenario() -> None:
        result, bridge, waits = await run_fetch(market_dir, history_config(bars=PARTIAL_BARS))

        assert result.outcome.complete and result.outcome.connected
        assert result.outcome.tries == RETRY.tries
        assert waits == [RETRY.first_wait, RETRY.first_wait * RETRY.factor]
        assert bridge.history_requests.qsize() == RETRY.tries

    asyncio.run(scenario())


def test_lost_connection_is_retried(market_dir: Path) -> None:
    async def scenario() -> None:
        result, bridge, waits = await run_fetch(market_dir, history_config(), wrap=LostOnce)

        assert result.outcome.complete and result.outcome.connected
        assert result.outcome.tries == RECOVERED_TRIES
        assert waits == [RETRY.first_wait]
        assert bridge.history_requests.qsize() == 1

    asyncio.run(scenario())


def test_disconnect_after_a_reply_is_reported(market_dir: Path) -> None:
    async def scenario() -> None:
        result, _bridge, waits = await run_fetch(market_dir, history_config(), wrap=DisconnectAfter)

        assert result.outcome.complete
        assert result.outcome.connected_before
        assert not result.outcome.connected_after
        assert result.outcome.tries == RETRY.tries
        assert waits == [RETRY.first_wait, RETRY.first_wait * RETRY.factor]

    asyncio.run(scenario())


def test_disconnect_before_a_reply_is_reported(market_dir: Path) -> None:
    def inject(client: BridgeClient) -> None:
        client.events.put_nowait(BridgeErrorEvent(BridgeErrorCode.DATA_DISCONNECTED, "feed down", None))

    async def scenario() -> None:
        single = RetryConfig(first_wait=0.0, factor=1.0, tries=1)
        result, _bridge, _waits = await run_fetch(market_dir, history_config(), before=inject, retry=single)

        assert not result.outcome.connected_before
        assert result.outcome.connected_after
        assert result.outcome.tries == 1

    asyncio.run(scenario())


def test_unknown_contract_is_a_final_answer_without_retry(market_dir: Path) -> None:
    async def scenario() -> None:
        config = FakeConfig(known_from="2027-01")  # TEST_EXPIRY is older, so the bridge does not know it
        result, bridge, waits = await run_fetch(market_dir, config)

        assert result.bars == ()
        assert result.outcome.complete
        assert result.outcome.connected
        assert result.outcome.unknown_contract
        assert result.outcome.tries == 1
        assert waits == []
        assert bridge.history_requests.qsize() == 1

    asyncio.run(scenario())
