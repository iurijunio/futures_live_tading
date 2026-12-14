from contracts.bar_store import StoreErrorCode
from nats.errors import Error as NatsError

DEPENDENCY_ERRORS = (NatsError, OSError, RuntimeError, ValueError)


class StoreReplyError(Exception):
    """A typed error reply from a bar-store subject."""

    def __init__(self, code: StoreErrorCode, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"store error ({code.value}): {detail}")


class UnexpectedReplyError(ValueError):
    def __init__(self, subject: str, message_type: str) -> None:
        self.subject = subject
        self.message_type = message_type
        super().__init__(f"{subject} replied with {message_type}")
