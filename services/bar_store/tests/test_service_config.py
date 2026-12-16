from pathlib import Path

import pytest
from bar_store.config import DEFAULT_LOCK_TIMEOUT, SERVICE_DIR, load_config

DEFAULT_KEEP = 3
DEFAULT_RETRIES = 5
DEFAULT_DELAY = 0.05
DEFAULT_STAGED_TIMEOUT = 300.0
DEFAULT_CACHE_IDLE = 60.0
CUSTOM_LOCK_TIMEOUT = 0.25
CUSTOM_STAGED_TIMEOUT = 30.0
CUSTOM_KEEP = 2
CUSTOM_RETRIES = 4


def test_default_config_uses_the_service_file() -> None:
    config = load_config()

    assert config.storage.data_dir == SERVICE_DIR / "var" / "bar_store"
    assert config.storage.keep_generations == DEFAULT_KEEP
    assert config.storage.manifest_retries == DEFAULT_RETRIES
    assert config.storage.manifest_retry_delay == DEFAULT_DELAY
    assert config.storage.lock_timeout == DEFAULT_LOCK_TIMEOUT
    assert config.storage.staged_batch_timeout_seconds == DEFAULT_STAGED_TIMEOUT
    assert config.storage.status_cache_idle_seconds == DEFAULT_CACHE_IDLE


def test_config_resolves_relative_paths_next_to_the_file(tmp_path: Path) -> None:
    path = tmp_path / "bar_store.toml"
    path.write_text(
        '[storage]\ndata_dir = "bars"\nkeep_generations = 2\n'
        "manifest_retries = 4\nmanifest_retry_delay = 0.01\n"
        f"lock_timeout = {CUSTOM_LOCK_TIMEOUT}\n"
        f"staged_batch_timeout_seconds = {CUSTOM_STAGED_TIMEOUT}\n"
        '[bus]\nnats_url = "nats://127.0.0.1:4222"\n',
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.storage.data_dir == tmp_path / "bars"
    assert config.storage.keep_generations == CUSTOM_KEEP
    assert config.storage.manifest_retries == CUSTOM_RETRIES
    assert config.storage.lock_timeout == CUSTOM_LOCK_TIMEOUT
    assert config.storage.staged_batch_timeout_seconds == CUSTOM_STAGED_TIMEOUT


def test_staged_timeout_cannot_be_zero_or_negative(tmp_path: Path) -> None:
    path = tmp_path / "bar_store.toml"
    path.write_text('[storage]\ndata_dir = "bars"\nstaged_batch_timeout_seconds = 0\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"storage\.staged_batch_timeout_seconds must be positive"):
        load_config(path)


def test_status_cache_idle_cannot_be_zero_or_negative(tmp_path: Path) -> None:
    path = tmp_path / "bar_store.toml"
    path.write_text('[storage]\ndata_dir = "bars"\nstatus_cache_idle_seconds = 0\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"storage\.status_cache_idle_seconds must be positive"):
        load_config(path)


def test_invalid_retention_is_named(tmp_path: Path) -> None:
    path = tmp_path / "bar_store.toml"
    path.write_text('[storage]\ndata_dir = "bars"\nkeep_generations = 0\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"storage\.keep_generations"):
        load_config(path)


@pytest.mark.parametrize(
    "text",
    ['[storage]\ndata_dir = "bars"\n', '[storage]\ndata_dir = "bars"\n[bus]\nnats_url = ""\n'],
)
def test_missing_or_empty_bus_url_is_named(text: str, tmp_path: Path) -> None:
    path = tmp_path / "bar_store.toml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match=r"bus\.nats_url"):
        load_config(path)
