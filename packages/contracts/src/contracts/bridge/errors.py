from enum import StrEnum


class BridgeProtocolError(ValueError):
    """A frame or message violates the bridge wire protocol."""


class FrameTooLargeError(BridgeProtocolError):
    def __init__(self, size: int, limit: int) -> None:
        self.size = size
        self.limit = limit
        super().__init__(f"frame of {size} bytes exceeds the {limit}-byte limit")


class UnknownMessageTypeError(BridgeProtocolError):
    def __init__(self, message_type: str) -> None:
        self.message_type = message_type
        super().__init__(f"unknown bridge message type: {message_type}")


class UnknownProtocolVersionError(BridgeProtocolError):
    def __init__(self, version: int) -> None:
        self.version = version
        super().__init__(f"unknown bridge protocol version: {version}")


class BridgeErrorCode(StrEnum):
    BAD_TOKEN = "bad_token"
    BAD_VERSION = "bad_version"
    UNKNOWN_CONTRACT = "unknown_contract"
    EXPIRED_CONTRACT = "expired_contract"
    REQUEST_FAILED = "request_failed"
    REQUEST_TIMEOUT = "request_timeout"
    DATA_DISCONNECTED = "data_disconnected"
    SIMULATED_FEED = "simulated_feed"
    INVALID_BAR = "invalid_bar"
