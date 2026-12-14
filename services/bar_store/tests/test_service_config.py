from pathlib import Path

import pytest
from bar_store.config import DEFAULT_LOCK_TIMEOUT, SERVICE_DIR, load_config

DEFAULT_KEEP = 3
DEFAULT_RETRIES = 5
DEFAULT_DELAY = 0.05
CUSTOM_LOCK_TIMEOUT = 0.25
CUSTOM_KEEP = 2
CUSTOM_RETRIES = 4


def test_default_config_uses_the_service_file() -> None:
    config = load_config()

    assert config.storage.data_dir == SERVICE_DIR / "var" / "bar_store"
    assert config.storage.keep_generations == DEFAULT_KEEP
    assert config.storage.manifest_retries == DEFAULT_RETRIES
    assert config.storage.manifest_retry_delay == DEFAULT_DELAY
    assert config.storage.lock_timeout == DEFAULT_LOCK_TIMEOUT


def test_config_resolves_relative_paths_next_to_the_file(tmp_path: Path) -> None:
    path = tmp_path / "bar_store.toml"
    path.write_text(
        '[storage]\ndata_dir = "bars"\nkeep_generations = 2\n'
        "manifest_retries = 4\nmanifest_retry_delay = 0.01\n"
        f"lock_timeout = {CUSTOM_LOCK_TIMEOUT}\n"
        '[bus]\nnats_url = "nats://127.0.0.1:4222"\n',
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.storage.data_dir == tmp_path / "bars"
    assert config.storage.keep_generations == CUSTOM_KEEP
    assert config.storage.manifest_retries == CUSTOM_RETRIES
    assert config.storage.lock_timeout == CUSTOM_LOCK_TIMEOUT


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
