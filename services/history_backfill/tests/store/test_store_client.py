import asyncio
from datetime import date

import pytest
from backfill_support import (
    FakeBus,
    bar,
    decode_requests,
    final_message,
    report_message,
    status_day,
    status_result,
    write_message,
    write_result,
)
from contracts.bar_store import (
    SCHEMA_VERSION,
    MarkFinalResult,
    StoreError,
    StoreErrorCode,
    decode_message,
)
from contracts.reference import ReferenceData
from contracts.subjects import BAR_STORE_MARK_FINAL, BAR_STORE_WRITE
from domain.bar_status import DayStatus
from history_backfill.store import StoreClient, StoreReplyError, StoreUnreachableError, UnexpectedReplyError
from nats.errors import NoRespondersError

FIRST = date(2026, 4, 1)
MIDDLE = date(2026, 4, 2)
LAST = date(2026, 4, 3)
INSERTED = 2
PAGES = 2


def test_write_and_mark_final_use_the_contracts_encoding(reference: ReferenceData) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        bus.reply_with(write_result(inserted=INSERTED), MarkFinalResult(SCHEMA_VERSION, DayStatus.FINAL))
        client = StoreClient(bus, reference.registry)

        written = await client.write(write_message([bar(1_775_616_000_000_000_000)]))
        marked = await client.mark_final(final_message(FIRST))

        assert written.inserted == INSERTED
        assert marked.status is DayStatus.FINAL
        assert [subject for subject, _ in bus.requests] == [BAR_STORE_WRITE, BAR_STORE_MARK_FINAL]
        messages = decode_requests(bus, reference.registry)
        assert messages[0].__struct_config__.tag == "write_bars"
        assert messages[1] == final_message(FIRST)

    asyncio.run(scenario())


def test_status_follows_paging_from_the_day_after_the_last_answer(reference: ReferenceData) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        bus.reply_with(
            status_result([status_day(FIRST, DayStatus.PARTIAL), status_day(MIDDLE, DayStatus.FINAL)]),
            status_result([status_day(LAST, DayStatus.NO_DATA)]),
        )
        client = StoreClient(bus, reference.registry)

        result = await client.status(report_message(FIRST, LAST))

        assert [day.trade_date for day in result.days] == ["2026-04-01", "2026-04-02", "2026-04-03"]
        assert len(bus.requests) == PAGES
        second = decode_message(bus.requests[1][1], reference.registry)
        assert second.first_trade_date == "2026-04-03"
        assert second.last_trade_date == "2026-04-03"
        assert second.as_of == report_message(FIRST, LAST).as_of

    asyncio.run(scenario())


def test_status_advances_a_day_after_an_empty_page(reference: ReferenceData) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        bus.reply_with(status_result([]), status_result([status_day(LAST, DayStatus.FINAL)]))
        client = StoreClient(bus, reference.registry)

        result = await client.status(report_message(FIRST, LAST))

        assert [day.trade_date for day in result.days] == ["2026-04-03"]
        second = decode_message(bus.requests[1][1], reference.registry)
        assert second.first_trade_date == "2026-04-02"

    asyncio.run(scenario())


def test_store_error_surfaces_its_code(reference: ReferenceData) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        bus.reply_with(StoreError(SCHEMA_VERSION, StoreErrorCode.FINAL_DAY_GUARD, "too many changes"))
        client = StoreClient(bus, reference.registry)

        with pytest.raises(StoreReplyError) as error:
            await client.write(write_message([bar(1_775_616_000_000_000_000)]))

        assert error.value.code is StoreErrorCode.FINAL_DAY_GUARD
        assert "too many changes" in str(error.value)

    asyncio.run(scenario())


def test_store_transport_error_is_wrapped_with_its_cause(reference: ReferenceData) -> None:
    async def scenario() -> None:
        class FailingBus(FakeBus):
            async def request(self, subject: str, payload: bytes) -> bytes:
                raise NoRespondersError("nats: no responders available for request")

        client = StoreClient(FailingBus(reference.registry), reference.registry)

        with pytest.raises(StoreUnreachableError) as raised:
            await client.mark_final(final_message(FIRST))

        assert isinstance(raised.value.__cause__, NoRespondersError)

    asyncio.run(scenario())


def test_programming_error_from_the_bus_is_not_wrapped(reference: ReferenceData) -> None:
    async def scenario() -> None:
        class BrokenBus(FakeBus):
            async def request(self, subject: str, payload: bytes) -> bytes:
                raise ValueError("programming bug")

        client = StoreClient(BrokenBus(reference.registry), reference.registry)

        with pytest.raises(ValueError, match="programming bug"):
            await client.mark_final(final_message(FIRST))

    asyncio.run(scenario())


def test_unexpected_reply_is_rejected(reference: ReferenceData) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        bus.reply_with(write_result())
        client = StoreClient(bus, reference.registry)

        with pytest.raises(UnexpectedReplyError, match=BAR_STORE_MARK_FINAL):
            await client.mark_final(final_message(FIRST))

    asyncio.run(scenario())
