import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
USER_PATH = re.compile(
    r"(?:[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|"
    r"/Users/[A-Za-z0-9._-]+|[A-Za-z]:[\\/]+Documents and Settings[\\/]+[A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
CALENDAR = re.compile(r"\b20\d{2}-\d{2}\b")
TEXT_SUFFIXES = {".cs", ".md", ".py", ".toml"}
CODE_SUFFIXES = {".cs", ".py"}
SKIP_PARTS = {".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "fixtures", "tests"}
DOC_SKIP = {ROOT / "docs" / "memory.md"}


def files() -> list[Path]:
    result: list[Path] = []
    for folder in ("bridge", "scripts", "packages", "docs"):
        result.extend(path for path in (ROOT / folder).rglob("*") if is_candidate(path))
    for name in ("README.md", "AGENTS.md", "pyproject.toml"):
        path = ROOT / name
        if path.exists():
            result.append(path)
    return result


def is_candidate(path: Path) -> bool:
    if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
        return False
    return not (path in DOC_SKIP or any(part in SKIP_PARTS for part in path.parts))


def findings() -> tuple[str, ...]:
    result: list[str] = []
    for path in files():
        text = path.read_text(encoding="utf-8", errors="replace")
        relative = path.relative_to(ROOT).as_posix()
        for number, line in enumerate(text.splitlines(), start=1):
            if USER_PATH.search(line):
                result.append(f"{relative}:{number} absolute user path")
            if path.suffix in CODE_SUFFIXES and CALENDAR.search(line):
                result.append(f"{relative}:{number} calendar literal")
    return tuple(result)


def main() -> int:
    issues = findings()
    if issues:
        print("static check failed")
        for issue in issues:
            print(issue)
        return 1
    print("static check ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
