from enum import StrEnum

import msgspec

from contracts.bar_store.messages import ContractKey

SCHEMA_VERSION = 1


class AlertKind(StrEnum):
    FINAL_DAY_GUARD = "final_day_guard"
    BRIDGE_UNREACHABLE = "bridge_unreachable"
    STORE_UNREACHABLE = "store_unreachable"
    STORE_ERROR = "store_error"
    DAY_NOT_FINAL = "day_not_final"


class AlertContractError(ValueError):
    """A history-backfill alert violates the shared wire format."""


class UnknownAlertVersionError(AlertContractError):
    def __init__(self, version: int) -> None:
        self.version = version
        super().__init__(f"unknown alert schema version: {version}")


class UnknownAlertTypeError(AlertContractError):
    def __init__(self, message_type: str) -> None:
        self.message_type = message_type
        super().__init__(f"unknown alert message type: {message_type}")


class AlertBase(msgspec.Struct, frozen=True, tag_field="type"):
    schema_version: int


class BackfillAlert(AlertBase, tag="backfill_alert"):
    kind: AlertKind
    contract: ContractKey | None
    trade_date: str | None
    detail: str
    at: int


AlertMessage = BackfillAlert
ALERT_TYPES = frozenset({BackfillAlert.__struct_config__.tag})


class MessageHeader(msgspec.Struct, frozen=True):
    type: str
    schema_version: int


def check_version(version: int) -> None:
    if version != SCHEMA_VERSION:
        raise UnknownAlertVersionError(version)


def encode_alert(message: AlertMessage) -> bytes:
    check_version(message.schema_version)
    return msgspec.json.encode(message)


def decode_alert(payload: bytes) -> AlertMessage:
    header = msgspec.json.decode(payload, type=MessageHeader)
    check_version(header.schema_version)
    if header.type not in ALERT_TYPES:
        raise UnknownAlertTypeError(header.type)
    return msgspec.json.decode(payload, type=AlertMessage)
