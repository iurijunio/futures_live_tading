import asyncio
from collections.abc import Iterator

import pytest

TASK_EXCEPTION = "Task exception was never retrieved"


def _record(failures: list[str], context: dict[str, object]) -> None:
    message = str(context.get("message", ""))
    if TASK_EXCEPTION in message:
        failures.append(message)


@pytest.fixture(autouse=True)
def fail_on_background_task_errors(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    failures: list[str] = []
    original = asyncio.new_event_loop

    def new_event_loop() -> asyncio.AbstractEventLoop:
        loop = original()
        loop.set_exception_handler(lambda _loop, context: _record(failures, context))
        return loop

    monkeypatch.setattr(asyncio, "new_event_loop", new_event_loop)
    monkeypatch.setattr(asyncio.events, "new_event_loop", new_event_loop)
    yield
    assert not failures, "; ".join(failures)
