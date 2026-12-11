from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from bridge_client.events import BarEvent
from contracts.bars import BarMessage
from contracts.bridge import PROTOCOL_VERSION, FeedStatus

NEW_YORK = ZoneInfo("America/New_York")
BREAK_HOUR = 17
WEEKEND_START = 5
DECEMBER = 12
ROLL_DAYS = 183
TICK_SCALED = 25
BASE_PRICE = 2050000
ROLL_BASE = 2100000
ROLL_BASE_AFTER = 2150000
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class CheckData:
    symbol: str
    expiry: str
    day: date
    other_day: date
    other_expiry: str
    bars: tuple[BarMessage, ...]
    live: tuple[BarEvent, ...]
    expected_roll: tuple[BarMessage, ...]
    roll_start: datetime | None
    roll_end: datetime | None
    session_open: datetime
    other_session_open: datetime
    last_break: datetime
    other_last_break: datetime
    outside_early: datetime
    outside_late: datetime


def ns(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000_000)


def utc_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def local_moment(day: date, hour: int, minute: int) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=NEW_YORK).astimezone(UTC)


def last_completed_session(today: date | None = None) -> date:
    now = datetime.now(UTC).astimezone(NEW_YORK)
    day = today or now.date()
    close = local_moment(day, 16, 0)
    while day.weekday() >= WEEKEND_START or (today is None and now < close and day == now.date()):
        day -= timedelta(days=1)
        close = local_moment(day, 16, 0)
    return day


def session_start(trading_day: date) -> datetime:
    """The 18:00 ET open that begins a trading day, on the evening before it.

    The evening after the last completed day belongs to a session that is still open,
    and the provider does not return it in full yet.
    """
    return local_moment(trading_day - timedelta(days=1), 18, 0)


def front_expiry(day: date) -> str:
    month = ((day.month - 1) // 3 + 1) * 3
    year = day.year
    expiry_date = third_friday(year, month)
    if day > expiry_date:
        month += 3
        if month > DECEMBER:
            month -= DECEMBER
            year += 1
        expiry_date = third_friday(year, month)
    return f"{year:04d}-{month:02d}"


def third_friday(year: int, month: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(4 - first.weekday()) % 7 + 14)


def opposite_day(day: date) -> date:
    """A past weekday half a year earlier, on the other side of daylight saving."""
    other = day - timedelta(days=ROLL_DAYS)
    while other.weekday() >= WEEKEND_START:
        other -= timedelta(days=1)
    return other


def make_bar(
    moment: datetime,
    symbol: str,
    expiry: str,
    source: str = "history",
    base: int = BASE_PRICE,
) -> BarMessage:
    scaled = base - (ns(moment) % (TICK_SCALED * 4))
    scaled -= scaled % TICK_SCALED
    return BarMessage(
        schema_version=2,
        symbol=symbol,
        expiry=expiry,
        ts=ns(moment),
        open=scaled,
        high=scaled + TICK_SCALED * 2,
        low=scaled - TICK_SCALED,
        close=scaled + TICK_SCALED,
        volume=100,
        source=source,
    )


def daily_bars(day: date, symbol: str, expiry: str) -> list[BarMessage]:
    start = utc_midnight(day)
    return [
        make_bar(start + timedelta(minutes=minute), symbol, expiry)
        for minute in range(1440)
        if (start + timedelta(minutes=minute)).astimezone(NEW_YORK).hour != BREAK_HOUR
    ]


def live_bars(day: date, symbol: str, expiry: str) -> tuple[BarEvent, ...]:
    evening = local_moment(day, 18, 0)
    return tuple(
        BarEvent(make_bar(evening + index * MINUTE, symbol, expiry, "live"), 0) for index in range(3)
    )


def roll_bars(
    bars: list[BarMessage],
    symbol: str,
    expiry: str,
    roll_start: date | None,
) -> tuple[tuple[BarMessage, ...], datetime | None, datetime | None]:
    expected_roll: tuple[BarMessage, ...] = ()
    roll_from = datetime.combine(roll_start, time.min, tzinfo=UTC) if roll_start else None
    roll_to = roll_from + timedelta(hours=2) if roll_from else None
    if roll_from is not None and roll_to is not None:
        bars.append(make_bar(roll_to + timedelta(hours=1), symbol, expiry, base=ROLL_BASE_AFTER))
        expected_roll = tuple(
            make_bar(roll_from + index * MINUTE, symbol, expiry, base=ROLL_BASE) for index in range(120)
        )
        bars.extend(expected_roll)
    return expected_roll, roll_from, roll_to


def build(
    day: date,
    symbol: str,
    expiry: str,
    roll_start: date | None = None,
) -> CheckData:
    bars = daily_bars(day, symbol, expiry)
    other = opposite_day(day)
    other_expiry = front_expiry(other)
    reopen = session_start(other)
    other_moments = [local_moment(other, 16, 59), *(reopen + index * MINUTE for index in range(3))]
    bars.extend(make_bar(moment, symbol, other_expiry) for moment in other_moments)

    session_open = session_start(day)
    bars.extend(make_bar(session_open + index * MINUTE, symbol, expiry) for index in range(3))
    live = live_bars(day, symbol, expiry)
    expected_roll, roll_from, roll_to = roll_bars(bars, symbol, expiry, roll_start)

    return CheckData(
        symbol=symbol,
        expiry=expiry,
        day=day,
        other_day=other,
        other_expiry=other_expiry,
        bars=tuple(sorted({(bar.expiry, bar.ts): bar for bar in bars}.values(), key=lambda bar: bar.ts)),
        live=live,
        expected_roll=expected_roll,
        roll_start=roll_from,
        roll_end=roll_to,
        session_open=session_open,
        other_session_open=reopen,
        last_break=local_moment(day, 16, 59),
        other_last_break=local_moment(other, 16, 59),
        outside_early=local_moment(day, 8, 30),
        outside_late=local_moment(day, 16, 30),
    )


def history_by_contract(check_data: CheckData) -> dict[tuple[str, str], tuple[BarMessage, ...]]:
    expiries = {bar.expiry for bar in check_data.bars}
    return {
        (check_data.symbol, expiry): tuple(bar for bar in check_data.bars if bar.expiry == expiry)
        for expiry in expiries
    }


def feed_status(check_data: CheckData) -> FeedStatus:
    return FeedStatus(PROTOCOL_VERSION, "CME", True, False, check_data.live[-1].bar.ts)
