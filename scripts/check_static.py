import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_FUNCTION_LINES = 40
SCAN_FOLDERS = ("bridge", "scripts", "packages", "services", "docs")
CODE_FOLDERS = ("bridge", "scripts", "packages", "services")
CACHE_PARTS = {".venv", "__pycache__", ".pytest_cache", ".ruff_cache"}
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
    for folder in SCAN_FOLDERS:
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


def python_files() -> list[Path]:
    result: list[Path] = []
    for folder in CODE_FOLDERS:
        result.extend(
            path
            for path in (ROOT / folder).rglob("*.py")
            if not any(part in CACHE_PARTS for part in path.parts)
        )
    return result


def oversized_functions() -> tuple[str, ...]:
    result: list[str] = []
    for path in python_files():
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = node.end_lineno - node.lineno + 1
                if length > MAX_FUNCTION_LINES:
                    result.append(f"{relative}:{node.lineno} function {node.name} has {length} lines")
    return tuple(result)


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
    result.extend(oversized_functions())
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
