from __future__ import annotations

import os

# This module is imported before any bar-store module that touches Arrow.
# Both settings are needed: the environment chooses the pool at Arrow init,
# and the explicit call makes the choice true for every later pool user.
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")

import pyarrow as pa

pa.set_memory_pool(pa.system_memory_pool())
