from collections.abc import Sequence
from typing import Protocol, get_args

import msgspec
from domain.bar_status import DayKind, DayStatus, MinuteStatus
from domain.registry import Registry

from contracts.bar_store.errors import (
    BatchTooLargeError,
    StoreErrorCode,
    UnknownStoreMessageTypeError,
    UnknownStoreVersionError,
)
from contracts.bars import BarMessage, validate_bar
from contracts.envelope import MessageHeader

SCHEMA_VERSION = 2
MAX_BARS_PER_BATCH = 3000


class ContractKey(msgspec.Struct, frozen=True):
    symbol: str
    expiry: str


class FetchRecord(msgspec.Struct, frozen=True):
    caller: str
    requested_start: int
    requested_end: int
    connection: str
    connected_before: bool
    connected_after: bool
    complete: bool
    fetched_at: int


class CalendarRow(msgspec.Struct, frozen=True):
    calendar_file: str
    row_key: str


class CalendarMismatch(msgspec.Struct, frozen=True):
    ts: int
    calendar_file: str
    row_key: str


class FlagCounts(msgspec.Struct, frozen=True):
    zero_volume: int
    suspect: int
    outlier: int
    volume_spike: int
    stale: int
    calendar_mismatch: int
    corrected: int


class MinuteRange(msgspec.Struct, frozen=True):
    start: int
    end: int


class MinuteStatusRange(msgspec.Struct, frozen=True):
    status: MinuteStatus
    ranges: list[MinuteRange]


class StatusDay(msgspec.Struct, frozen=True):
    trade_date: str
    status: DayStatus
    kind: DayKind
    reason: str | None
    calendar_row: CalendarRow | None
    minutes: list[MinuteStatusRange]
    final: bool = False  # the store holds an active final mark, whatever the calendar says


class MessageBase(msgspec.Struct, frozen=True, tag_field="type"):
    schema_version: int


class WriteBars(MessageBase, tag="write_bars"):
    contract: ContractKey
    fetch_record: FetchRecord | None
    force: bool
    bars: list[BarMessage]


class WriteResult(MessageBase, tag="write_result"):
    inserted: int
    corrected: int
    unchanged: int
    flags: FlagCounts
    calendar_mismatch: list[CalendarMismatch]
    forced: bool
    generation: int


class MarkFinal(MessageBase, tag="mark_final"):
    contract: ContractKey
    trade_date: str
    fetch_record: FetchRecord


class MarkFinalResult(MessageBase, tag="mark_final_result"):
    status: DayStatus


class LastTs(MessageBase, tag="last_ts"):
    contract: ContractKey


class LastTsResult(MessageBase, tag="last_ts_result"):
    ts: int | None


class StatusReport(MessageBase, tag="status_report"):
    contract: ContractKey
    first_trade_date: str
    last_trade_date: str
    as_of: int


class StatusReportResult(MessageBase, tag="status_report_result"):
    days: list[StatusDay]


class StageBars(MessageBase, tag="stage_bars"):
    batch_id: str
    trade_date: str
    contract: ContractKey
    fetch_record: FetchRecord
    force: bool
    bars: list[BarMessage]


class StageBarsResult(MessageBase, tag="stage_bars_result"):
    batch_id: str
    bars: int


class BatchMark(msgspec.Struct, frozen=True):
    contract: ContractKey
    trade_date: str
    fetch_record: FetchRecord


class BatchDayKey(msgspec.Struct, frozen=True):
    contract: ContractKey
    trade_date: str


class CommitBatch(MessageBase, tag="commit_batch"):
    batch_id: str
    staged: list[BatchDayKey]
    marks: list[BatchMark]


class StagedDayView(Protocol):
    contract: ContractKey
    trade_date: str


def staged_match(message: CommitBatch, staged: Sequence[StagedDayView]) -> bool:
    """True when the store holds exactly the staged days the commit states, and it is not empty."""
    expected = {(item.contract, item.trade_date) for item in message.staged}
    actual = {(item.contract, item.trade_date) for item in staged}
    return expected == actual and (bool(message.staged) or bool(message.marks))


class BatchDayResult(msgspec.Struct, frozen=True):
    contract: ContractKey
    trade_date: str
    status: DayStatus | None
    error_code: StoreErrorCode | None
    error_detail: str | None
    inserted: int
    corrected: int
    unchanged: int
    flags: FlagCounts
    calendar_mismatch: list[CalendarMismatch]
    forced: bool
    generation: int


class CommitBatchResult(MessageBase, tag="commit_batch_result"):
    generation: int
    days: list[BatchDayResult]


class StoreError(MessageBase, tag="error"):
    code: StoreErrorCode
    detail: str


StoreMessage = (
    WriteBars
    | WriteResult
    | MarkFinal
    | MarkFinalResult
    | StageBars
    | StageBarsResult
    | CommitBatch
    | CommitBatchResult
    | LastTs
    | LastTsResult
    | StatusReport
    | StatusReportResult
    | StoreError
)
MESSAGE_TYPES = frozenset(member.__struct_config__.tag for member in get_args(StoreMessage))


def check_version(version: int) -> None:
    if version != SCHEMA_VERSION:
        raise UnknownStoreVersionError(version)


def validate_message(message: StoreMessage, registry: Registry) -> None:
    if isinstance(message, WriteBars):
        _check_batch_size(message.bars)
        for bar in message.bars:
            validate_bar(bar, registry)
    elif isinstance(message, StageBars):
        _check_batch_size(message.bars)


def _check_batch_size(bars: list[BarMessage]) -> None:
    if len(bars) > MAX_BARS_PER_BATCH:
        raise BatchTooLargeError(len(bars), MAX_BARS_PER_BATCH)


def encode_message(message: StoreMessage, registry: Registry) -> bytes:
    check_version(message.schema_version)
    validate_message(message, registry)
    return msgspec.json.encode(message)


def decode_message(payload: bytes, registry: Registry) -> StoreMessage:
    header = msgspec.json.decode(payload, type=MessageHeader)
    check_version(header.schema_version)
    if header.type not in MESSAGE_TYPES:
        raise UnknownStoreMessageTypeError(header.type)
    message = msgspec.json.decode(payload, type=StoreMessage)
    validate_message(message, registry)
    return message
