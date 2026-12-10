from contracts.bridge import BridgeErrorCode


class BridgeClientError(Exception):
    """Base error for a failed bridge operation."""


class ConnectionRejectedError(BridgeClientError):
    def __init__(self, code: BridgeErrorCode, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"bridge rejected the connection ({code.value}): {detail}")


class BridgeTimeoutError(BridgeClientError):
    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(f"bridge request timed out: {detail}")


class BridgeResponseError(BridgeClientError):
    def __init__(self, request_id: int | None, code: BridgeErrorCode, detail: str) -> None:
        self.request_id = request_id
        self.code = code
        self.detail = detail
        super().__init__(f"bridge error ({code.value}) on request {request_id}: {detail}")


class HistoryIncompleteError(BridgeClientError):
    def __init__(self, request_id: int, detail: str) -> None:
        self.request_id = request_id
        super().__init__(f"incomplete history {request_id}: {detail}")
