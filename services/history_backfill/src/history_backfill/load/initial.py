from __future__ import annotations

from domain.expiry import Contract

from history_backfill.day import DayBackfill
from history_backfill.load.planner import LoadPlan, LoadPlanner


class InitialLoad:
    """Drives `DayBackfill` over the planner's contracts and days, newest first."""

    def __init__(self, planner: LoadPlanner, backfill: DayBackfill) -> None:
        self.planner = planner
        self.backfill = backfill

    async def run(self) -> None:
        for symbol in self.planner.symbols():
            for contract in self.planner.contracts(symbol):
                plan = await self.planner.plan(contract)
                if plan.empty or await self._backfill_empty(contract, plan):
                    break

    async def _backfill_empty(self, contract: Contract, plan: LoadPlan) -> bool:
        """Backfills the pending days; True when the data source has no bars for the whole contract.

        The answers of this run decide it, because calendar statuses can stay unverified or unknown
        after any fetch and would otherwise keep the walk going into years without data.
        """
        if not plan.days:
            return False
        answers = [(await self.backfill.run(contract, day)).empty for day in plan.days]
        if (await self.planner.plan(contract)).empty:
            return True
        return not plan.has_data and all(answers)
