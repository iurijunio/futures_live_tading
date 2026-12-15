from __future__ import annotations

from domain.expiry import Contract

from history_backfill.day.backfill import DayBackfill
from history_backfill.holes.state import Hole


async def ask_hole(hole: Hole, backfill: DayBackfill) -> bool:
    """Fetches one hole for each chosen contract; True when bars arrived and the hole is gone."""
    filled: Contract | None = None
    for contract in hole.contracts:
        result = await backfill.retry_hole(contract, hole.trade_date)
        if filled is None and result.has_bars:
            filled = contract
    if filled is None:
        return False
    backfill.holes.claim(hole, filled)
    return True
