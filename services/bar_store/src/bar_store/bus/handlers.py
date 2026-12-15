from __future__ import annotations

from contracts.bar_store import (
    SCHEMA_VERSION,
    CommitBatch,
    LastTs,
    MarkFinal,
    StageBars,
    StatusReport,
    StoreError,
    WriteBars,
    decode_message,
    encode_message,
)
from contracts.bar_store.errors import StoreErrorCode, StoreProtocolError
from contracts.errors import InvalidBarError, UnknownSchemaVersionError
from domain.batch_checks import BatchRejectError
from service_kit.logging import log_event

from bar_store.batch_write import BatchWriter, WriteError
from bar_store.batch_write.errors import from_reject
from bar_store.status_report import StatusReader
from bar_store.storage.errors import StorageError

REPLY_ERRORS = (
    WriteError,
    BatchRejectError,
    InvalidBarError,
    UnknownSchemaVersionError,
    StoreProtocolError,
    StorageError,
    OSError,
    ValueError,
)


class BusHandlers:
    """Encodes and decodes the four bar-store subjects; work stays in the writer or reader."""

    def __init__(self, writer: BatchWriter, reader: StatusReader) -> None:
        self.writer = writer
        self.reader = reader

    def write(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if not isinstance(message, WriteBars):
                raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.write expects write_bars")
            return encode_message(self.writer.write(message), registry)
        except REPLY_ERRORS as exc:
            return self._error(exc)

    def mark_final(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if not isinstance(message, MarkFinal):
                raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.mark_final expects mark_final")
            return encode_message(self.writer.mark_final(message), registry)
        except REPLY_ERRORS as exc:
            return self._error(exc)

    def batch(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if isinstance(message, StageBars):
                return encode_message(self.writer.stage_bars(message), registry)
            if isinstance(message, CommitBatch):
                return encode_message(self.writer.commit_batch(message), registry)
            raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.batch expects stage_bars or commit_batch")
        except REPLY_ERRORS as exc:
            return self._error(exc)

    def last_ts(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if not isinstance(message, LastTs):
                raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.last_ts expects last_ts")
            return encode_message(self.reader.last_ts(message), registry)
        except REPLY_ERRORS as exc:
            return self._error(exc, "query_rejected")
        except Exception as exc:  # noqa: BLE001 - every request must get a reply
            return self._error(StorageError(str(exc)), "query_rejected")

    def status(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if not isinstance(message, StatusReport):
                raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.status expects status_report")
            return encode_message(self.reader.report(message), registry)
        except REPLY_ERRORS as exc:
            return self._error(exc, "query_rejected")
        except Exception as exc:  # noqa: BLE001 - every request must get a reply
            return self._error(StorageError(str(exc)), "query_rejected")

    def _error(self, exc: Exception, event: str = "write_rejected") -> bytes:
        if isinstance(exc, WriteError):
            error = StoreError(schema_version=SCHEMA_VERSION, code=exc.code, detail=exc.detail)
        elif isinstance(exc, BatchRejectError):
            rejected = from_reject(exc)
            error = StoreError(schema_version=SCHEMA_VERSION, code=rejected.code, detail=rejected.detail)
        elif isinstance(exc, (StorageError, OSError)):
            error = StoreError(
                schema_version=SCHEMA_VERSION, code=StoreErrorCode.STORAGE_FAILURE, detail=str(exc)
            )
        else:
            error = StoreError(
                schema_version=SCHEMA_VERSION, code=StoreErrorCode.INVALID_BAR, detail=str(exc)
            )
        log_event(event, code=error.code.value, detail=error.detail)
        return encode_message(error, self.writer.reference.registry)
