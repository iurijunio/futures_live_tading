import asyncio

import pytest
from bridge_client import (
    BarEvent,
    BridgeClient,
    FakeBridge,
    FakeConfig,
    GapEvent,
    HistoryBehavior,
    SessionLostEvent,
)
from bridge_client.connection import Connection
from contracts.bridge import BridgeErrorCode, BridgeMessage, HistoryRequest
from sample_data import (
    EXPIRY,
    MINUTE_NS,
    START_NS,
    SYMBOL,
    client_config,
    events_until,
    make_bar,
    make_live_bar,
    next_events,
    wait_until,
)

END_NS = START_NS + 10 * MINUTE_NS
LIVE_DELAY_MS = 7
RETRY_ATTEMPTS = 2
SECOND_REQUEST = 2


def test_bar_closing_during_recovery_is_merged_without_duplicates() -> None:
    async def scenario() -> None:
        first = make_bar(START_NS)
        last = make_bar(START_NS + 2 * MINUTE_NS)
        live = make_live_bar(START_NS + MINUTE_NS, delay=LIVE_DELAY_MS)
        config = FakeConfig(
            history={(SYMBOL, EXPIRY): (last, first)},
            history_delay=0.05,
        )
        bridge = FakeBridge(config)
        port = await bridge.start()
        client = BridgeClient(client_config(port))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
            await asyncio.wait_for(bridge.history_requests.get(), 0.5)
            await bridge.connections[-1].send(live)

            events = await next_events(client, 3)
            bars = [event for event in events if isinstance(event, BarEvent)]
            assert [event.bar.ts for event in bars] == [
                START_NS,
                START_NS + MINUTE_NS,
                START_NS + 2 * MINUTE_NS,
            ]
            assert bars[1].bar.source == "live"
            assert bars[1].close_delay_ms == LIVE_DELAY_MS
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_failed_recovery_reports_the_gap_after_retries() -> None:
    async def scenario() -> None:
        config = FakeConfig(
            behavior=HistoryBehavior.ERROR,
            history_error_code=BridgeErrorCode.REQUEST_FAILED,
        )
        bridge = FakeBridge(config)
        port = await bridge.start()
        client = BridgeClient(
            client_config(
                port,
                clock=lambda: END_NS,
                recovery_retries=1,
                recovery_retry_delay=0,
            )
        )
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
            await wait_until(lambda: bridge.history_requests.qsize() >= RETRY_ATTEMPTS)
            events = await events_until(
                client, lambda items: any(isinstance(item, GapEvent) for item in items)
            )
            gap = next(item for item in events if isinstance(item, GapEvent))
            assert (gap.start, gap.end) == (START_NS, END_NS)
            assert not any(isinstance(item, BarEvent) for item in events)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_short_recovery_reports_the_leading_gap_then_delivers_bars() -> None:
    async def scenario() -> None:
        later = make_bar(START_NS + 2 * MINUTE_NS)
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): (later,)}))
        port = await bridge.start()
        client = BridgeClient(
            client_config(
                port,
                clock=lambda: END_NS,
                recovery_retries=1,
                recovery_retry_delay=0,
            )
        )
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
            await wait_until(lambda: bridge.history_requests.qsize() >= RETRY_ATTEMPTS)
            events = await next_events(client, RETRY_ATTEMPTS)
            gap = next(item for item in events if isinstance(item, GapEvent))
            bar = next(item for item in events if isinstance(item, BarEvent))
            assert (gap.start, gap.end) == (START_NS, START_NS + 2 * MINUTE_NS)
            assert bar.bar.ts == START_NS + 2 * MINUTE_NS
            assert events.index(gap) < events.index(bar)
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_since_recovery_works_for_a_restarted_client() -> None:
    async def scenario() -> None:
        bars = (make_bar(START_NS), make_bar(START_NS + MINUTE_NS))
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): bars}))
        port = await bridge.start()
        first = BridgeClient(client_config(port, clock=lambda: END_NS))
        try:
            await first.connect()
            await first.subscribe(SYMBOL, EXPIRY, since=START_NS)
            first_events = await next_events(first, 2)
        finally:
            await first.close()

        second = BridgeClient(client_config(port, clock=lambda: END_NS))
        try:
            await second.connect()
            await second.subscribe(SYMBOL, EXPIRY, since=START_NS)
            second_events = await next_events(second, 2)
            assert [event.bar.ts for event in second_events] == [event.bar.ts for event in first_events]
        finally:
            await second.close()
            await bridge.stop()

    asyncio.run(scenario())


def _fail_history_sends(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    attempts: list[int] = []
    original_send = Connection.send

    async def failing_send(self: Connection, message: BridgeMessage) -> None:
        if isinstance(message, HistoryRequest):
            attempts.append(1)
            raise ConnectionResetError("peer reset")
        await original_send(self, message)

    monkeypatch.setattr(Connection, "send", failing_send)
    return attempts


async def _send_failure_scenario(attempts: list[int]) -> None:
    bridge = FakeBridge(FakeConfig())
    port = await bridge.start()
    client = BridgeClient(
        client_config(
            port,
            clock=lambda: END_NS,
            recovery_retries=1,
            recovery_retry_delay=0,
        )
    )
    try:
        await client.connect()
        await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
        await wait_until(lambda: len(attempts) >= RETRY_ATTEMPTS)
        events = await events_until(client, lambda items: any(isinstance(item, GapEvent) for item in items))
        gap = next(item for item in events if isinstance(item, GapEvent))
        assert (gap.start, gap.end) == (START_NS, END_NS)
        subscription = client._live.subscriptions.get(SYMBOL, EXPIRY)
        assert subscription is not None and subscription.recovering is False

        await bridge.connections[-1].send(make_live_bar(START_NS + 3 * MINUTE_NS))
        delivered = await events_until(
            client, lambda items: any(isinstance(item, BarEvent) for item in items)
        )
        bar = next(item for item in delivered if isinstance(item, BarEvent))
        assert bar.bar.ts == START_NS + 3 * MINUTE_NS
    finally:
        await client.close()
        await bridge.stop()


def test_send_failure_during_recovery_reports_gap_and_keeps_live_flowing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(_send_failure_scenario(_fail_history_sends(monkeypatch)))


def test_live_only_drop_fetches_bars_from_the_subscription_time() -> None:
    async def scenario() -> None:
        now_ns = [START_NS + 3 * MINUTE_NS]
        bars = (
            make_bar(START_NS + 3 * MINUTE_NS),
            make_bar(START_NS + 4 * MINUTE_NS),
        )
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): bars}))
        port = await bridge.start()
        client = BridgeClient(client_config(port, clock=lambda: now_ns[0], reconnect_base_delay=0.01))
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY)
            await wait_until(lambda: bridge.subscribe_requests.qsize() >= 1)
            now_ns[0] = START_NS + 5 * MINUTE_NS

            await bridge.connections[-1].close()
            await wait_until(lambda: bridge.history_requests.qsize() >= 1)
            events = [
                event for event in await next_events(client, 3) if not isinstance(event, SessionLostEvent)
            ]
            assert [event.bar.ts for event in events if isinstance(event, BarEvent)] == [
                START_NS + 3 * MINUTE_NS,
                START_NS + 4 * MINUTE_NS,
            ]
            assert not any(isinstance(event, GapEvent) for event in events)
            request = bridge.history_requests.get_nowait()
            assert request.start == START_NS + 3 * MINUTE_NS
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())


def test_second_drop_during_recovery_retries_after_reconnect() -> None:
    async def scenario() -> None:
        end_ns = START_NS + 5 * MINUTE_NS
        bars = tuple(make_bar(START_NS + index * MINUTE_NS) for index in range(5))
        bridge = FakeBridge(FakeConfig(history={(SYMBOL, EXPIRY): bars}, history_delay=0.2))
        port = await bridge.start()
        client = BridgeClient(
            client_config(
                port,
                clock=lambda: end_ns,
                history_timeout=2,
                reconnect_base_delay=0.01,
                reconnect_max_delay=0.02,
                recovery_retries=0,
                recovery_retry_delay=0,
            )
        )
        try:
            await client.connect()
            await client.subscribe(SYMBOL, EXPIRY, since=START_NS)
            await wait_until(lambda: bridge.history_requests.qsize() >= 1)
            await bridge.connections[-1].close()
            await wait_until(lambda: bridge.history_requests.qsize() >= SECOND_REQUEST)

            events = await events_until(
                client,
                lambda items: sum(isinstance(item, BarEvent) for item in items) == len(bars),
                timeout=1,
            )
            assert [event.bar.ts for event in events if isinstance(event, BarEvent)] == [
                bar.ts for bar in bars
            ]
        finally:
            await client.close()
            await bridge.stop()

    asyncio.run(scenario())
