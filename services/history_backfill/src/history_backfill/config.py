from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SERVICE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_FILE = SERVICE_DIR / "history_backfill.toml"
TOKEN_ENV = "NT_BRIDGE_TOKEN"  # static-ok: environment variable name, not a secret
DEFAULT_HOST = "127.0.0.1"  # static-ok: local default, overridden by the config file
DEFAULT_PORT = 9090
MAX_PORT = 65535
DEFAULT_HISTORY_TIMEOUT = 60.0
DEFAULT_REQUEST_TIMEOUT = 30.0
DEFAULT_FIRST_WAIT = 1.0
DEFAULT_FACTOR = 2.0
DEFAULT_TRIES = 3
DEFAULT_SHORT_DAY_RATIO = 0.5
DEFAULT_SHORT_DAY_TRIES = 5
DEFAULT_UPDATE_HOURS = 15  # one run per closed session, late enough for NinjaTrader's corrections


@dataclass(frozen=True, slots=True)
class BridgeConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    history_timeout: float = DEFAULT_HISTORY_TIMEOUT


@dataclass(frozen=True, slots=True)
class StoreConfig:
    nats_url: str
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT


@dataclass(frozen=True, slots=True)
class RetryConfig:
    first_wait: float = DEFAULT_FIRST_WAIT
    factor: float = DEFAULT_FACTOR
    tries: int = DEFAULT_TRIES


@dataclass(frozen=True, slots=True)
class ScheduleConfig:
    update_delay: timedelta = timedelta(hours=DEFAULT_UPDATE_HOURS)


@dataclass(frozen=True, slots=True)
class LoadConfig:
    max_bridge_failures: int
    request_months: int
    short_day_ratio: float = DEFAULT_SHORT_DAY_RATIO
    short_day_tries: int = DEFAULT_SHORT_DAY_TRIES
    earliest: Mapping[str, date] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BackfillConfig:
    bridge: BridgeConfig
    store: StoreConfig
    retry: RetryConfig
    schedule: ScheduleConfig
    load: LoadConfig
    token: str


def load_config(path: Path = DEFAULT_CONFIG_FILE) -> BackfillConfig:
    with path.open("rb") as stream:
        raw = tomllib.load(stream)
    bridge = raw.get("bridge", {})
    store = raw.get("store", {})
    retry = raw.get("retry", {})
    schedule = raw.get("schedule", {})
    config = BackfillConfig(
        bridge=BridgeConfig(
            host=bridge.get("host", DEFAULT_HOST),
            port=bridge.get("port", DEFAULT_PORT),
            history_timeout=bridge.get("history_timeout", DEFAULT_HISTORY_TIMEOUT),
        ),
        store=StoreConfig(
            nats_url=_nats_url(path, store),
            request_timeout=store.get("request_timeout", DEFAULT_REQUEST_TIMEOUT),
        ),
        retry=RetryConfig(
            first_wait=retry.get("first_wait", DEFAULT_FIRST_WAIT),
            factor=retry.get("factor", DEFAULT_FACTOR),
            tries=retry.get("tries", DEFAULT_TRIES),
        ),
        schedule=ScheduleConfig(
            update_delay=timedelta(hours=schedule.get("update_delay_hours", DEFAULT_UPDATE_HOURS)),
        ),
        load=_load(path, raw.get("load", {})),
        token=os.environ.get(TOKEN_ENV, ""),
    )
    _validate(path, config)
    return config


def _load(path: Path, raw: Mapping[str, Any]) -> LoadConfig:
    limit = _whole_number(path, raw, "max_bridge_failures")
    months = _whole_number(path, raw, "request_months")
    return LoadConfig(
        max_bridge_failures=limit,
        request_months=months,
        short_day_ratio=raw.get("short_day_ratio", DEFAULT_SHORT_DAY_RATIO),
        short_day_tries=raw.get("short_day_tries", DEFAULT_SHORT_DAY_TRIES),
        earliest=_earliest(path, raw),
    )


def _whole_number(path: Path, raw: Mapping[str, Any], key: str) -> int:
    if key not in raw:
        raise ValueError(f"{path}: load.{key} is required")
    value = raw[key]
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{path}: load.{key} must be a whole number of at least 1")
    return value


def _earliest(path: Path, raw: Mapping[str, Any]) -> Mapping[str, date]:
    result: dict[str, date] = {}
    for symbol, value in raw.get("earliest", {}).items():
        try:
            result[symbol] = value if isinstance(value, date) else date.fromisoformat(str(value))
        except ValueError as exc:
            raise ValueError(f"{path}: load.earliest.{symbol} must be a trade date") from exc
    return result


def _nats_url(path: Path, store: Mapping[str, Any]) -> str:
    if "nats_url" not in store:
        raise ValueError(f"{path}: store.nats_url is required")
    url = store["nats_url"]
    if not isinstance(url, str) or not url.startswith("nats://"):
        raise ValueError(f"{path}: store.nats_url must start with nats://")
    return url


def _validate(path: Path, config: BackfillConfig) -> None:
    _validate_endpoints(path, config)
    _validate_timing(path, config)
    _validate_short_days(path, config.load)
    if not config.token:
        raise ValueError(f"{TOKEN_ENV} is not set")


def _validate_endpoints(path: Path, config: BackfillConfig) -> None:
    if not config.bridge.host:
        raise ValueError(f"{path}: bridge.host must not be empty")
    if not 1 <= config.bridge.port <= MAX_PORT:
        raise ValueError(f"{path}: bridge.port must be between 1 and {MAX_PORT}")
    if config.bridge.history_timeout <= 0:
        raise ValueError(f"{path}: bridge.history_timeout must be positive")
    if config.store.request_timeout <= 0:
        raise ValueError(f"{path}: store.request_timeout must be positive")


def _validate_timing(path: Path, config: BackfillConfig) -> None:
    if config.retry.first_wait < 0:
        raise ValueError(f"{path}: retry.first_wait cannot be negative")
    if config.retry.factor < 1:
        raise ValueError(f"{path}: retry.factor must be at least 1")
    if config.retry.tries < 1:
        raise ValueError(f"{path}: retry.tries must be at least 1")
    if config.schedule.update_delay < timedelta(0):
        raise ValueError(f"{path}: schedule.update_delay_hours cannot be negative")


def _validate_short_days(path: Path, load: LoadConfig) -> None:
    if not 0 < load.short_day_ratio < 1:
        raise ValueError(f"{path}: load.short_day_ratio must be between 0 and 1")
    if not isinstance(load.short_day_tries, int) or load.short_day_tries < 1:
        raise ValueError(f"{path}: load.short_day_tries must be a whole number of at least 1")
