from __future__ import annotations

from contracts.bar_store import (
    MarkFinal,
    StoreError,
    WriteBars,
    decode_message,
    encode_message,
)
from contracts.bar_store.errors import StoreErrorCode, StoreProtocolError
from contracts.errors import InvalidBarError, UnknownSchemaVersionError
from domain.batch_checks import BatchRejectError

from bar_store.batch_write import BatchWriter, WriteError
from bar_store.batch_write.errors import from_reject
from bar_store.logging import log_event
from bar_store.storage.errors import StorageError


class BusHandlers:
    """Encodes and decodes the two write subjects; all storage work stays in the writer."""

    def __init__(self, writer: BatchWriter) -> None:
        self.writer = writer

    def write(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if not isinstance(message, WriteBars):
                raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.write expects write_bars")
            return encode_message(self.writer.write(message), registry)
        except (
            WriteError,
            BatchRejectError,
            InvalidBarError,
            UnknownSchemaVersionError,
            StoreProtocolError,
            StorageError,
            ValueError,
        ) as exc:
            return self._error(exc)

    def mark_final(self, payload: bytes) -> bytes:
        registry = self.writer.reference.registry
        try:
            message = decode_message(payload, registry)
            if not isinstance(message, MarkFinal):
                raise WriteError(StoreErrorCode.INVALID_BAR, "bar_store.mark_final expects mark_final")
            return encode_message(self.writer.mark_final(message), registry)
        except (
            WriteError,
            BatchRejectError,
            InvalidBarError,
            UnknownSchemaVersionError,
            StoreProtocolError,
            StorageError,
            ValueError,
        ) as exc:
            return self._error(exc)

    def _error(self, exc: Exception) -> bytes:
        if isinstance(exc, WriteError):
            error = StoreError(schema_version=1, code=exc.code, detail=exc.detail)
        elif isinstance(exc, BatchRejectError):
            rejected = from_reject(exc)
            error = StoreError(schema_version=1, code=rejected.code, detail=rejected.detail)
        elif isinstance(exc, StorageError):
            error = StoreError(schema_version=1, code=StoreErrorCode.STORAGE_FAILURE, detail=str(exc))
        else:
            error = StoreError(schema_version=1, code=StoreErrorCode.INVALID_BAR, detail=str(exc))
        log_event("write_rejected", code=error.code.value, detail=error.detail)
        return encode_message(error, self.writer.reference.registry)
