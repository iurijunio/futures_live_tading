from __future__ import annotations

import traceback

from service_kit.logging import log_event


def log_unexpected_error(where: str, exc: BaseException) -> None:
    """Logs a programming error with its traceback under its own event, never as an outage."""
    log_event(
        "unexpected_error",
        where=where,
        error_type=type(exc).__name__,
        error=str(exc),
        traceback="".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    )
