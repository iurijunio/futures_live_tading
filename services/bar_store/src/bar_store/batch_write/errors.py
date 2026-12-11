from __future__ import annotations

from contracts.bar_store.errors import StoreErrorCode
from domain.batch_checks import BatchRejectError, RejectCode

REJECT_CODES = {
    RejectCode.MISSING_FETCH_RECORD: StoreErrorCode.MISSING_FETCH_RECORD,
    RejectCode.WRONG_CONTRACT: StoreErrorCode.WRONG_CONTRACT,
    RejectCode.LIVE_BAR: StoreErrorCode.LIVE_BAR,
    RejectCode.INVALID_BAR: StoreErrorCode.INVALID_BAR,
    RejectCode.OUTSIDE_CONTRACT_LIFE: StoreErrorCode.OUTSIDE_CONTRACT_LIFE,
    RejectCode.FINAL_BEFORE_CLOSE: StoreErrorCode.FINAL_BEFORE_CLOSE,
    RejectCode.FINAL_DAY_GUARD: StoreErrorCode.FINAL_DAY_GUARD,
}


class WriteError(Exception):
    """A rejected batch that must be returned as a typed bus error."""

    def __init__(self, code: StoreErrorCode, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail)


def from_reject(error: BatchRejectError) -> WriteError:
    check = error.check
    detail = error.detail
    if error.bar_ts is not None:
        detail = f"bar {error.bar_ts}: {detail}"
    return WriteError(REJECT_CODES[error.code], f"{check}: {detail}")
