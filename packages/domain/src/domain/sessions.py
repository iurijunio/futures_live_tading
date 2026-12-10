from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
SATURDAY_WEEKDAY = 5
BREAK_START = time(17, 0)
BREAK_END = time(18, 0)
TRADING_DAY_WEEKDAYS = frozenset({0, 1, 2, 3, 4})
SESSION_OPEN_WEEKDAYS = frozenset({6, 0, 1, 2, 3})


def trading_day(ts: datetime) -> date | None:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    local = ts.astimezone(NEW_YORK)
    if local.weekday() == SATURDAY_WEEKDAY:
        return None
    local_time = local.time()
    if BREAK_START <= local_time < BREAK_END:
        return None
    if local_time < BREAK_START:
        return local.date() if local.weekday() in TRADING_DAY_WEEKDAYS else None
    if local.weekday() in SESSION_OPEN_WEEKDAYS:
        return local.date() + timedelta(days=1)
    return None
