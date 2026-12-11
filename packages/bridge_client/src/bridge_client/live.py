import asyncio
from dataclasses import dataclass, field

from contracts.bars import BarMessage, validate_bar
from contracts.bridge import Bar, FeedStatus, LateTick
from domain.registry import Registry

from bridge_client.events import (
    BarEvent,
    BridgeEvent,
    FeedStatusEvent,
    GapEvent,
    LateTickEvent,
)

ContractKey = tuple[str, str]


@dataclass(slots=True)
class Subscription:
    symbol: str
    expiry: str
    request_id: int
    origin: int
    start: int | None
    last_ts: int | None = None
    recovering: bool = False
    buffered: list[tuple[BarMessage, int]] = field(default_factory=list)


class SubscriptionBook:
    def __init__(self) -> None:
        self._items: dict[ContractKey, Subscription] = {}

    def add(self, subscription: Subscription) -> None:
        self._items[(subscription.symbol, subscription.expiry)] = subscription

    def get(self, symbol: str, expiry: str) -> Subscription | None:
        return self._items.get((symbol, expiry))

    def remove(self, symbol: str, expiry: str) -> Subscription | None:
        return self._items.pop((symbol, expiry), None)

    def all(self) -> tuple[Subscription, ...]:
        return tuple(self._items.values())


class LiveFeed:
    """Orders and deduplicates bars delivered to the caller."""

    def __init__(self, events: asyncio.Queue[BridgeEvent], registry: Registry) -> None:
        self.events = events
        self.registry = registry
        self.subscriptions = SubscriptionBook()

    def on_bar(self, message: Bar) -> None:
        validate_bar(message.bar, self.registry)
        subscription = self.subscriptions.get(message.bar.symbol, message.bar.expiry)
        if subscription is None:
            return
        if subscription.recovering:
            subscription.buffered.append((message.bar, message.close_delay_ms))
            return
        self._deliver(subscription, message.bar, message.close_delay_ms)

    def on_late_tick(self, message: LateTick) -> None:
        self.events.put_nowait(LateTickEvent(message.symbol, message.expiry, message.bar_ts))

    def on_feed_status(self, message: FeedStatus) -> None:
        self.events.put_nowait(FeedStatusEvent(message))

    def set_recovery_start(self, subscription: Subscription, start: int | None) -> None:
        subscription.start = start

    def start_recovery(self, subscription: Subscription) -> int | None:
        if subscription.recovering or subscription.start is None:
            return None
        subscription.recovering = True
        return subscription.start

    def next_start(self, subscription: Subscription) -> int:
        if subscription.last_ts is not None:
            return subscription.last_ts + 1
        if subscription.start is not None:
            return subscription.start
        return subscription.origin

    def end_recovery(
        self,
        subscription: Subscription,
        bars: tuple[BarMessage, ...],
        gap: tuple[int, int] | None,
        detail: str | None,
    ) -> None:
        if gap is not None:
            self.events.put_nowait(
                GapEvent(
                    subscription.symbol,
                    subscription.expiry,
                    gap[0],
                    gap[1],
                    detail or "history gap",
                )
            )
        merged: dict[int, tuple[BarMessage, int]] = {bar.ts: (bar, 0) for bar in bars}
        for bar, delay in subscription.buffered:
            merged.setdefault(bar.ts, (bar, delay))
        subscription.recovering = False
        if gap is None:
            subscription.start = None
        subscription.buffered = []
        for ts in sorted(merged):
            bar, delay = merged[ts]
            self._deliver(subscription, bar, delay)

    def _deliver(self, subscription: Subscription, bar: BarMessage, delay: int) -> None:
        if subscription.last_ts is None:
            subscription.last_ts = bar.ts
            self.events.put_nowait(BarEvent(bar, delay))
            return
        if bar.ts < subscription.last_ts:
            self.events.put_nowait(
                GapEvent(
                    subscription.symbol,
                    subscription.expiry,
                    bar.ts,
                    subscription.last_ts,
                    "out-of-order live bar",
                )
            )
            return
        if bar.ts > subscription.last_ts:
            subscription.last_ts = bar.ts
            self.events.put_nowait(BarEvent(bar, delay))
