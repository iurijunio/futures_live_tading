from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_FILE = SERVICE_DIR / "bar_store.toml"
DEFAULT_LOCK_TIMEOUT = 2.0
DEFAULT_STAGED_BATCH_TIMEOUT_SECONDS = 300.0
DEFAULT_STATUS_CACHE_IDLE_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class StorageConfig:
    data_dir: Path
    keep_generations: int = 3
    manifest_retries: int = 5
    manifest_retry_delay: float = 0.05
    lock_timeout: float = DEFAULT_LOCK_TIMEOUT
    staged_batch_timeout_seconds: float = DEFAULT_STAGED_BATCH_TIMEOUT_SECONDS
    status_cache_idle_seconds: float = DEFAULT_STATUS_CACHE_IDLE_SECONDS


@dataclass(frozen=True, slots=True)
class BusConfig:
    nats_url: str


@dataclass(frozen=True, slots=True)
class BarStoreConfig:
    storage: StorageConfig
    bus: BusConfig


def load_config(path: Path = DEFAULT_CONFIG_FILE) -> BarStoreConfig:
    with path.open("rb") as stream:
        raw = tomllib.load(stream)
    storage = raw["storage"]
    data_dir = Path(storage["data_dir"])
    if not data_dir.is_absolute():
        data_dir = path.parent / data_dir
    config = StorageConfig(
        data_dir=data_dir,
        keep_generations=storage.get("keep_generations", 3),
        manifest_retries=storage.get("manifest_retries", 5),
        manifest_retry_delay=storage.get("manifest_retry_delay", 0.05),
        lock_timeout=storage.get("lock_timeout", DEFAULT_LOCK_TIMEOUT),
        staged_batch_timeout_seconds=_staged_batch_timeout(path, storage),
        status_cache_idle_seconds=_status_cache_idle_seconds(path, storage),
    )
    _validate(path, config)
    return BarStoreConfig(storage=config, bus=BusConfig(nats_url=_nats_url(path, raw.get("bus", {}))))


def _nats_url(path: Path, bus: dict[str, object]) -> str:
    if "nats_url" not in bus:
        raise ValueError(f"{path}: bus.nats_url is required")
    url = bus["nats_url"]
    if not isinstance(url, str) or not url.startswith("nats://"):
        raise ValueError(f"{path}: bus.nats_url must start with nats://")
    return url


def _staged_batch_timeout(path: Path, storage: dict[str, object]) -> float:
    value = storage.get("staged_batch_timeout_seconds", DEFAULT_STAGED_BATCH_TIMEOUT_SECONDS)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{path}: storage.staged_batch_timeout_seconds must be positive")
    return float(value)


def _status_cache_idle_seconds(path: Path, storage: dict[str, object]) -> float:
    value = storage.get("status_cache_idle_seconds", DEFAULT_STATUS_CACHE_IDLE_SECONDS)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"{path}: storage.status_cache_idle_seconds must be positive")
    return float(value)


def _validate(path: Path, config: StorageConfig) -> None:
    if config.keep_generations < 1:
        raise ValueError(f"{path}: storage.keep_generations must be at least 1")
    if config.manifest_retries < 1:
        raise ValueError(f"{path}: storage.manifest_retries must be at least 1")
    if config.manifest_retry_delay < 0:
        raise ValueError(f"{path}: storage.manifest_retry_delay cannot be negative")
    if config.lock_timeout < 0:
        raise ValueError(f"{path}: storage.lock_timeout cannot be negative")
    if config.staged_batch_timeout_seconds <= 0:
        raise ValueError(f"{path}: storage.staged_batch_timeout_seconds must be positive")
