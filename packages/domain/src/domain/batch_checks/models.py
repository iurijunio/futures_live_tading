from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from domain.bars import NS_PER_MINUTE
from domain.expiry import Contract

__all__ = [
    "NS_PER_MINUTE",
    "Batch",
    "BatchBar",
    "BatchRejectError",
    "FetchRecord",
    "RejectCode",
    "StoredBar",
]


class BatchBar(Protocol):
    """The bar fields the reject rules need; the wire struct satisfies this protocol."""

    symbol: str
    expiry: str
    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int
    source: str


class StoredBar(Protocol):
    """Stored values used by the final-day replacement guard."""

    open: int
    high: int
    low: int
    close: int
    volume: int


class FetchRecord(Protocol):
    """The fetch time is the only field the reject rules read."""

    fetched_at: datetime


class RejectCode(StrEnum):
    MISSING_FETCH_RECORD = "missing_fetch_record"
    WRONG_CONTRACT = "wrong_contract"
    LIVE_BAR = "live_bar"
    INVALID_BAR = "invalid_bar"
    OUTSIDE_CONTRACT_LIFE = "outside_contract_life"
    FINAL_BEFORE_CLOSE = "final_before_close"
    FINAL_DAY_GUARD = "final_day_guard"


class BatchRejectError(Exception):
    def __init__(
        self,
        code: RejectCode,
        check: str,
        detail: str,
        bar_ts: int | None = None,
    ) -> None:
        self.code = code
        self.check = check
        self.detail = detail
        self.bar_ts = bar_ts
        super().__init__(f"{check}: {detail}")


@dataclass(frozen=True, slots=True)
class Batch:
    contract: Contract
    bars: Sequence[BatchBar]
    fetch_record: FetchRecord | None = None
    force: bool = False
