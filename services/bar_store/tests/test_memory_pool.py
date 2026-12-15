from __future__ import annotations

import bar_store  # noqa: F401 - importing the service selects the pool
import pyarrow as pa


def test_service_selects_system_memory_pool() -> None:
    assert pa.default_memory_pool().backend_name == "system"
