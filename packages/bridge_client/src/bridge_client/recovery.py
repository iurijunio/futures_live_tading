import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from contracts.bars import BarMessage, validate_bar
from domain.registry import Registry

from bridge_client.errors import BridgeClientError

HistoryFetch = Callable[[int, int], Awaitable[tuple[BarMessage, ...]]]
Clock = Callable[[], int]


@dataclass(frozen=True, slots=True)
class RecoveryOutcome:
    bars: tuple[BarMessage, ...]
    gap: tuple[int, int] | None
    detail: str | None


def leading_gap(bars: tuple[BarMessage, ...], start: int) -> tuple[int, int] | None:
    if not bars or bars[0].ts <= start:
        return None
    return (start, bars[0].ts)


class Recovery:
    """Retries history and reports the range it could not recover."""

    def __init__(
        self,
        fetch: HistoryFetch,
        clock: Clock,
        retries: int,
        retry_delay: float,
        registry: Registry,
    ) -> None:
        self.fetch = fetch
        self.clock = clock
        self.retries = retries
        self.retry_delay = retry_delay
        self.registry = registry

    async def run(self, start: int) -> RecoveryOutcome:
        end = self.clock()
        outcome = RecoveryOutcome((), (start, end), "history unavailable")
        for attempt in range(self.retries + 1):
            try:
                bars = await self.fetch(start, end)
            except (BridgeClientError, OSError) as exc:
                outcome = RecoveryOutcome((), (start, end), str(exc))
            else:
                for bar in bars:
                    validate_bar(bar, self.registry)
                gap = leading_gap(bars, start)
                detail = "history starts after the requested range" if gap else None
                outcome = RecoveryOutcome(bars, gap, detail)
                if gap is None:
                    return outcome
            if attempt < self.retries:
                await asyncio.sleep(self.retry_delay)
        return outcome
