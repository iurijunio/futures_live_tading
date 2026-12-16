from enum import StrEnum


class StoreErrorCode(StrEnum):
    LIVE_BAR = "live_bar"
    MISSING_FETCH_RECORD = "missing_fetch_record"
    WRONG_CONTRACT = "wrong_contract"
    BATCH_TOO_LARGE = "batch_too_large"
    INVALID_BAR = "invalid_bar"
    OUTSIDE_CONTRACT_LIFE = "outside_contract_life"
    FINAL_DAY_GUARD = "final_day_guard"
    FINAL_BEFORE_CLOSE = "final_before_close"
    UNKNOWN_CONTRACT = "unknown_contract"
    UNKNOWN_BATCH = "unknown_batch"
    STORAGE_FAILURE = "storage_failure"


class StoreProtocolError(ValueError):
    """A bar-store message violates the shared wire format."""


class BatchTooLargeError(StoreProtocolError):
    def __init__(self, count: int, limit: int) -> None:
        self.count = count
        self.limit = limit
        self.code = StoreErrorCode.BATCH_TOO_LARGE
        super().__init__(f"batch of {count} bars exceeds the {limit}-bar limit")


class UnknownStoreVersionError(StoreProtocolError):
    def __init__(self, version: int) -> None:
        self.version = version
        super().__init__(f"unknown bar-store schema version: {version}")


class UnknownStoreMessageTypeError(StoreProtocolError):
    def __init__(self, message_type: str) -> None:
        self.message_type = message_type
        super().__init__(f"unknown bar-store message type: {message_type}")
