from pathlib import Path

import pytest
from contracts.bridge import MESSAGE_TYPES, decode_message, encode_message
from domain.registry import Registry

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures" / "bridge"


@pytest.mark.parametrize("path", sorted(FIXTURE_DIR.glob("*.json")), ids=lambda path: path.stem)
def test_fixture_round_trips(path: Path, registry: Registry) -> None:
    payload = path.read_bytes().strip()
    message = decode_message(payload, registry)
    assert type(message).__struct_config__.tag == path.stem
    assert encode_message(message, registry) == payload


def test_fixture_set_covers_every_message_type() -> None:
    assert {path.stem for path in FIXTURE_DIR.glob("*.json")} == set(MESSAGE_TYPES)
