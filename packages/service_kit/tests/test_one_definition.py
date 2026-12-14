from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE_GLOBS = ("packages/*/src/**/*.py", "services/*/src/**/*.py")
PATTERNS = {
    "def log_event": re.compile(r"^\s*def log_event\b"),
    "def to_ns": re.compile(r"^\s*def to_ns\b"),
    "EPOCH =": re.compile(r"^EPOCH(?:\s*:\s*[^=]+)?\s*="),
    "NS_PER_MICROSECOND =": re.compile(r"^NS_PER_MICROSECOND(?:\s*:\s*int)?\s*="),
    "NS_PER_MINUTE =": re.compile(r"^NS_PER_MINUTE(?:\s*:\s*int)?\s*="),
    "class MessageHeader": re.compile(r"^\s*class MessageHeader\b"),
}


def find_definitions() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {name: [] for name in PATTERNS}
    for pattern in SOURCE_GLOBS:
        for path in sorted(ROOT.glob(pattern)):
            source = path.read_text(encoding="utf-8")
            for number, line in enumerate(source.splitlines(), 1):
                for name, definition in PATTERNS.items():
                    if definition.search(line):
                        location = path.relative_to(ROOT).as_posix()
                        found[name].append(f"{location}:{number}")
    return found


def test_each_shared_definition_exists_once() -> None:
    found = find_definitions()
    failures = [
        f"{name} defined {len(locations)} times: {', '.join(locations)}"
        for name, locations in found.items()
        if len(locations) != 1
    ]

    assert not failures, "\n".join(failures)


def test_definition_pattern_matches_an_annotated_assignment() -> None:
    for name, assignment in (
        ("EPOCH =", "EPOCH: datetime = datetime(1970, 1, 1, tzinfo=UTC)"),
        ("NS_PER_MICROSECOND =", "NS_PER_MICROSECOND: int = 1_000"),
        ("NS_PER_MINUTE =", "NS_PER_MINUTE: int = 60_000_000_000"),
    ):
        pattern = PATTERNS[name]
        assert pattern.search(assignment), name
        assert not pattern.search(f"_{assignment}"), name
