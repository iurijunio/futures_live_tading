from __future__ import annotations

from datetime import date

from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.day import DayBackfill
from history_backfill.fetch import FetchResult
from history_backfill.load.bridge_watch import BridgeWatch
from history_backfill.load.planner import DayClass, LoadPlanner, classify
from history_backfill.schedule import FetchObserver

WALK_DONE = "done"
PENDING_UNKNOWN = "unknown"


class InitialLoad:
    """Walks each symbol's contracts newest first, one range of months per request."""

    def __init__(
        self,
        planner: LoadPlanner,
        backfill: DayBackfill,
        observer: FetchObserver,
        watch: BridgeWatch,
    ) -> None:
        self.planner = planner
        self.backfill = backfill
        self.observer = observer
        self.watch = watch
        self.fault = False  # a trading contract answered unknown: a setup fault for the current symbol

    async def run(self) -> bool:
        """False when the bridge stopped the whole load; the next start resumes it.

        A setup fault stops only the symbol it happened on: the bridge is shared, the setup is not.
        """
        for symbol in self.planner.symbols():
            if not await self._load_symbol(symbol):
                return False
        return True

    async def _load_symbol(self, symbol: str) -> bool:
        self.fault = False
        for contract in self.planner.forward(symbol):
            found = await self._walk(contract)
            if self._stopped():
                return await self._stop(symbol)
            if not found:
                break  # nothing listed beyond this contract has bars yet
        for contract in self.planner.contracts(symbol):
            found = await self._walk(contract)
            if self._stopped():
                return await self._stop(symbol)
            if not found and contract.last_minute.date() < self.planner.today():
                break  # an expired contract with no bars: the symbol's stop rule
        return True

    def _stopped(self) -> bool:
        return self.fault or self.watch.stalled

    async def _stop(self, symbol: str) -> bool:
        if self.watch.stalled:
            await self.watch.report_stall()
            return False
        log_event("initial_load_stopped", reason="setup_fault", symbol=symbol, position=self._position())
        return True

    def _position(self) -> str:
        if self.watch.position is None:
            return ""
        key, day = self.watch.position
        return f"{key.symbol} {key.expiry} {day}"

    async def _walk(self, contract: Contract) -> bool:
        """True when the contract has bars somewhere in its history the walk reached."""
        limit = self.planner.empty_limit(contract.symbol)
        found = False
        empties = 0
        for first, last in self.planner.ranges(contract):
            if self._stopped():
                return found
            unknown = await self._range(contract, first, last)
            classes = {classify(day) for day in await self.planner.status(contract, first, last)}
            if DayClass.DATA in classes:
                found, empties = True, 0
            elif DayClass.PENDING not in classes:
                empties += 1  # every day answered with no bars, or nothing to answer
            if unknown:
                return found or await self._stored(contract)  # the source does not know it: the store decides
            if empties >= limit:
                return found
        return found

    async def _stored(self, contract: Contract) -> bool:
        """True when the store already holds bars for the contract, anywhere in its history."""
        first, last = self.planner.history_span(contract)
        days = await self.planner.status(contract, first, last)
        return any(classify(day) is DayClass.DATA for day in days)

    async def _range(self, contract: Contract, first: date, last: date) -> bool:
        """Fetches the pending days of one range with one request; True when the source does not know it."""
        days = await self.planner.status(contract, first, last)
        pending = sorted(
            date.fromisoformat(day.trade_date) for day in days if classify(day) is DayClass.PENDING
        )
        if not pending:
            return False
        self.watch.at(contract, pending[0])
        span = (
            self.planner.session_span(contract.symbol, pending[0])[0],
            self.planner.session_span(contract.symbol, pending[-1])[1],
        )
        result = await self.observer.fetch_range(contract.symbol, contract.expiry, *span)
        if not result.outcome.complete and not result.outcome.unknown_contract:
            return False  # an incomplete range is retried by the next range or start; nothing is written
        await self._settle(contract, pending, result, span)
        return result.outcome.unknown_contract

    async def _settle(
        self,
        contract: Contract,
        pending: list[date],
        result: FetchResult,
        span: tuple[int, int],
    ) -> None:
        for day in pending:
            self.watch.at(contract, day)
            start, end = self.planner.session_span(contract.symbol, day)
            bars = tuple(item for item in result.bars if start <= item.ts < end)
            answer = FetchResult(bars, result.outcome)
            outcome = await self.backfill.settle(contract, day, answer, span)
            self.fault = self.fault or outcome.unknown_open
            if self._stopped():
                return
