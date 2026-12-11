from pathlib import Path

import pytest
from bar_store.config import StorageConfig


@pytest.fixture
def config(tmp_path: Path) -> StorageConfig:
    return StorageConfig(
        data_dir=tmp_path / "data",
        keep_generations=3,
        manifest_retries=2,
        manifest_retry_delay=0.0,
    )
