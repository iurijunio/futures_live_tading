from __future__ import annotations

from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.day import DayBackfill
from history_backfill.load.bridge_watch import BridgeWatch
from history_backfill.load.planner import LoadPlan, LoadPlanner


class InitialLoad:
    """Drives `DayBackfill` over the planner's contracts and days, newest first."""

    def __init__(self, planner: LoadPlanner, backfill: DayBackfill, watch: BridgeWatch) -> None:
        self.planner = planner
        self.backfill = backfill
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
        for contract in self.planner.contracts(symbol):
            plan = await self.planner.plan(contract)
            if plan.empty:
                break
            if await self._backfill_empty(contract, plan):
                break
            if self.watch.stalled:
                await self.watch.report_stall()
                return False
            if self.fault:
                log_event(
                    "initial_load_stopped", reason="setup_fault", symbol=symbol, position=self._position()
                )
                break
        return True

    def _position(self) -> str:
        if self.watch.position is None:
            return ""
        key, day = self.watch.position
        return f"{key.symbol} {key.expiry} {day}"

    async def _backfill_empty(self, contract: Contract, plan: LoadPlan) -> bool:
        """Backfills the pending days; True when the data source has no bars for the whole contract.

        The answers of this run decide it, because calendar statuses can stay unverified or unknown
        after any fetch and would otherwise keep the walk going into years without data.
        """
        if not plan.days:
            return False
        answers: list[bool] = []
        for day in plan.days:
            self.watch.at(contract, day)
            result = await self.backfill.run(contract, day)
            answers.append(result.empty)
            self.fault = self.fault or result.unknown_open
            if self.fault or self.watch.stalled:
                return False
        if (await self.planner.plan(contract)).empty:
            return True
        return not plan.has_data and all(answers)
