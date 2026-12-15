from __future__ import annotations

import pytest
from bar_store.status_report import reader as status_reader
from contracts.bar_store import SCHEMA_VERSION, ContractKey, LastTs, StatusReport, WriteBars
from contracts.bar_store.errors import StoreErrorCode
from support import ServiceBundle, encode, error_from

LAST_TS = "bar_store.last_ts"
STATUS = "bar_store.status"


def test_query_subjects_reject_wrong_message_type(service: ServiceBundle) -> None:
    wrong = WriteBars(
        schema_version=SCHEMA_VERSION,
        contract=ContractKey("ZZZZ", "2026-04"),
        fetch_record=None,
        force=False,
        bars=[],
    )
    payload = encode(wrong)

    last_ts_error = error_from(service.bus.request(LAST_TS, payload))
    status_error = error_from(service.bus.request(STATUS, payload))

    assert last_ts_error.code is StoreErrorCode.INVALID_BAR
    assert status_error.code is StoreErrorCode.INVALID_BAR
    assert "expects last_ts" in last_ts_error.detail
    assert "expects status_report" in status_error.detail


def test_query_subjects_reject_unknown_contract(service: ServiceBundle) -> None:
    contract = ContractKey("NOPE", "2026-04")
    last_ts = encode(LastTs(schema_version=SCHEMA_VERSION, contract=contract))
    status = encode(
        StatusReport(
            schema_version=SCHEMA_VERSION,
            contract=contract,
            first_trade_date="2026-04-01",
            last_trade_date="2026-04-02",
            as_of=0,
        )
    )

    assert error_from(service.bus.request(LAST_TS, last_ts)).code is StoreErrorCode.UNKNOWN_CONTRACT
    assert error_from(service.bus.request(STATUS, status)).code is StoreErrorCode.UNKNOWN_CONTRACT


def test_query_os_error_replies_storage_failure(
    service: ServiceBundle,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def missing_manifest(*_args: object) -> None:
        raise FileNotFoundError("manifest is gone")

    monkeypatch.setattr(status_reader, "current_files", missing_manifest)
    payload = encode(LastTs(schema_version=SCHEMA_VERSION, contract=ContractKey("ZZZZ", "2026-04")))

    error = error_from(service.bus.request(LAST_TS, payload))

    assert error.code is StoreErrorCode.STORAGE_FAILURE
    assert '"event":"query_rejected"' in capsys.readouterr().out


def test_malformed_query_still_gets_a_reply(service: ServiceBundle) -> None:
    error = error_from(service.bus.request(LAST_TS, b"{not-json"))

    assert error.code is StoreErrorCode.INVALID_BAR
    assert "JSON" in error.detail
