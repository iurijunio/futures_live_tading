from pathlib import Path

import msgspec
import pytest
from contracts.alerts import (
    SCHEMA_VERSION,
    AlertKind,
    BackfillAlert,
    UnknownAlertTypeError,
    UnknownAlertVersionError,
    decode_alert,
    encode_alert,
)
from contracts.bar_store import ContractKey

FIXTURE = Path(__file__).parents[2] / "fixtures" / "alerts" / "backfill_alert.json"
NEXT_VERSION = SCHEMA_VERSION + 1


def sample_alert() -> BackfillAlert:
    alert = decode_alert(FIXTURE.read_bytes().strip())
    assert isinstance(alert, BackfillAlert)
    return alert


def test_fixture_round_trips() -> None:
    payload = FIXTURE.read_bytes().strip()

    alert = decode_alert(payload)

    assert encode_alert(alert) == payload
    assert alert.contract == ContractKey(symbol="MNQ", expiry="2027-03")
    assert alert.trade_date == "2026-04-20"


def test_unknown_version_is_rejected() -> None:
    payload = FIXTURE.read_bytes().replace(
        f'"schema_version":{SCHEMA_VERSION}'.encode(),
        f'"schema_version":{NEXT_VERSION}'.encode(),
        1,
    )

    with pytest.raises(UnknownAlertVersionError) as error:
        decode_alert(payload)

    assert error.value.version == NEXT_VERSION


def test_unknown_type_is_rejected() -> None:
    payload = msgspec.json.encode({"type": "nope", "schema_version": SCHEMA_VERSION})

    with pytest.raises(UnknownAlertTypeError) as error:
        decode_alert(payload)

    assert error.value.message_type == "nope"


@pytest.mark.parametrize("kind", list(AlertKind))
def test_every_kind_round_trips(kind: AlertKind) -> None:
    alert = msgspec.structs.replace(sample_alert(), kind=kind)

    decoded = decode_alert(encode_alert(alert))

    assert decoded == alert
    assert decoded.kind is kind


def test_contract_and_trade_date_can_be_absent() -> None:
    alert = msgspec.structs.replace(sample_alert(), contract=None, trade_date=None)

    decoded = decode_alert(encode_alert(alert))

    assert decoded.contract is None
    assert decoded.trade_date is None
