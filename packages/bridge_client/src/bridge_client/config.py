from collections.abc import Callable
from dataclasses import dataclass
from time import time_ns


@dataclass(frozen=True, slots=True)
class ClientConfig:
    token: str
    host: str = "127.0.0.1"
    port: int = 9090
    heartbeat_interval: float = 5.0
    heartbeat_timeout: float = 15.0
    connect_timeout: float = 5.0
    history_timeout: float = 5.0
    reconnect_base_delay: float = 1.0
    reconnect_max_delay: float = 30.0
    recovery_retries: int = 2
    recovery_retry_delay: float = 0.25
    clock: Callable[[], int] = time_ns
