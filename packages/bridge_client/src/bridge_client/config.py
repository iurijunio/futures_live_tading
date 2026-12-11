from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from time import time_ns

from contracts.reference import load_reference
from domain.registry import Registry

MARKET_DIR = Path(__file__).resolve().parents[4] / "config" / "market"


@cache
def load_registry(market_dir: Path) -> Registry:
    return load_reference(market_dir).registry


def default_registry() -> Registry:
    return load_registry(MARKET_DIR)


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
    market_dir: Path = MARKET_DIR

    @property
    def registry(self) -> Registry:
        return load_registry(self.market_dir)
