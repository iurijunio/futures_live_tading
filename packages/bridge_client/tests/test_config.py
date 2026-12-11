import shutil
from decimal import Decimal
from pathlib import Path

from bridge_client import ClientConfig
from bridge_client.config import MARKET_DIR, default_registry, load_registry
from contracts.reference import load_reference

TICK_SIZE_LINE = 'tick_size = "0.25"'


def test_default_registry_loads_from_market_files() -> None:
    registry = default_registry()

    assert registry.symbols() == load_reference(MARKET_DIR).registry.symbols()
    assert registry.get("MNQ").tick_size == Decimal("0.25")


def test_default_registry_is_loaded_once() -> None:
    assert default_registry() is default_registry()


def test_client_config_defaults_to_the_repo_market_dir() -> None:
    assert ClientConfig(token="test-token").market_dir == MARKET_DIR


def test_client_config_loads_an_overridden_market_dir(tmp_path: Path) -> None:
    market_dir = tmp_path / "market"
    shutil.copytree(MARKET_DIR, market_dir)
    instruments = market_dir / "instruments.toml"
    instruments.write_text(
        instruments.read_text(encoding="utf-8").replace(TICK_SIZE_LINE, 'tick_size = "0.50"', 1),
        encoding="utf-8",
    )
    config = ClientConfig(token="test-token", market_dir=market_dir)

    assert config.registry.get("MNQ").tick_size == Decimal("0.50")
    assert config.registry is load_registry(market_dir)
