import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SERVICES_ROOT = ROOT / "services"
SOURCE_ROOTS = (
    ROOT / "packages" / "domain" / "src",
    ROOT / "packages" / "contracts" / "src",
    ROOT / "packages" / "bridge_client" / "src",
    ROOT / "scripts",
    SERVICES_ROOT,
)
SKIP_PARTS = frozenset({"tests", "fixtures", "__pycache__", ".venv"})


def registry_symbols() -> tuple[str, ...]:
    path = ROOT / "config" / "market" / "instruments.toml"
    with path.open("rb") as handle:
        document = tomllib.load(handle)
    return tuple(row["symbol"] for row in document["instruments"])


def find_symbols(root: Path, symbols: tuple[str, ...]) -> tuple[Path, ...]:
    if not root.exists():
        return ()
    findings: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if SKIP_PARTS.intersection(path.parts):
            continue
        text = path.read_text(encoding="utf-8")
        if any(re.search(rf"\b{re.escape(symbol)}\b", text) for symbol in symbols):
            findings.append(path)
    return tuple(findings)


def test_required_scan_roots_have_sources() -> None:
    missing = [
        root.relative_to(ROOT).as_posix()
        for root in SOURCE_ROOTS
        if root != SERVICES_ROOT and not any(root.rglob("*.py"))
    ]

    assert missing == []


def test_registry_symbols_are_only_in_data_and_tests() -> None:
    symbols = registry_symbols()
    assert symbols

    findings = [
        path.relative_to(ROOT).as_posix() for root in SOURCE_ROOTS for path in find_symbols(root, symbols)
    ]
    assert findings == []


def test_a_symbol_added_to_source_is_found(tmp_path: Path) -> None:
    symbol = registry_symbols()[0]
    source = tmp_path / "module.py"
    source.write_text(f'name = "{symbol}"\n', encoding="utf-8")

    assert find_symbols(tmp_path, (symbol,)) == (source,)
