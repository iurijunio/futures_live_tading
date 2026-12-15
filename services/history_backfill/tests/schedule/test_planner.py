from datetime import date, timedelta
from pathlib import Path

from backfill_support import windows_for
from contracts.reference import ReferenceData
from daily_support import make_shared_close_market
from domain.bars import to_ns
from domain.calendar import session_close
from history_backfill.config import ScheduleConfig
from history_backfill.schedule import DailyPlanner, RunDue, RunKind

DAY = date(2026, 4, 1)
BOTH_GROUPS = 2
SCHEDULE = ScheduleConfig(timedelta(minutes=30), timedelta(hours=15))


def close_at(reference: ReferenceData, group: str, day: date, delay: timedelta) -> int:
    close = session_close(day, reference.calendar_groups[group], reference.holidays[group])
    assert close is not None
    return to_ns(close + delay)


def next_four(reference: ReferenceData, after: int) -> tuple[RunDue, ...]:
    planner = DailyPlanner(windows_for(reference), SCHEDULE)
    result: list[RunDue] = []
    for _ in range(4):
        batch = planner.next_due(after)
        assert len(batch) == 1
        result.append(batch[0])
        after = batch[0].at
    return tuple(result)


def previous_second(reference: ReferenceData) -> int:
    return close_at(reference, "equity_index", DAY - timedelta(days=1), SCHEDULE.second_delay)


def test_due_times_follow_each_group_close(daily_reference: ReferenceData) -> None:
    dues = next_four(daily_reference, previous_second(daily_reference))

    assert [(item.kind, item.trade_date, item.group) for item in dues] == [
        (RunKind.AFTER_CLOSE, DAY, "metals"),
        (RunKind.AFTER_CLOSE, DAY, "equity_index"),
        (RunKind.SECOND, DAY, "metals"),
        (RunKind.SECOND, DAY, "equity_index"),
    ]
    assert [item.at for item in dues] == [
        close_at(daily_reference, "metals", DAY, SCHEDULE.after_close_delay),
        close_at(daily_reference, "equity_index", DAY, SCHEDULE.after_close_delay),
        close_at(daily_reference, "metals", DAY, SCHEDULE.second_delay),
        close_at(daily_reference, "equity_index", DAY, SCHEDULE.second_delay),
    ]
    assert [item.at for item in dues] == sorted(item.at for item in dues)


def test_listed_contract_and_the_next_one_are_selected(daily_reference: ReferenceData) -> None:
    dues = next_four(daily_reference, previous_second(daily_reference))

    for due in dues:
        expected = {
            "equity_index": [("TSTA", "2026-04"), ("TSTA", "2026-07")],
            "metals": [("TSTB", "2026-04"), ("TSTB", "2027-03")],
        }[due.group]
        assert [(item.symbol, item.expiry) for item in due.contracts] == expected


def test_groups_sharing_a_close_both_get_a_run(tmp_path: Path) -> None:
    reference = make_shared_close_market(tmp_path / "market")

    dues = DailyPlanner(windows_for(reference), SCHEDULE).next_due(previous_second(reference))

    assert len(dues) == BOTH_GROUPS
    assert {item.group for item in dues} == {"equity_index", "metals"}
    assert {item.kind for item in dues} == {RunKind.AFTER_CLOSE}
    assert {item.trade_date for item in dues} == {DAY}
    assert {item.at for item in dues} == {
        close_at(reference, group, DAY, SCHEDULE.after_close_delay) for group in ("equity_index", "metals")
    }


def test_no_run_is_due_before_a_session_closes(daily_reference: ReferenceData) -> None:
    before_close = close_at(daily_reference, "equity_index", DAY, -timedelta(minutes=1))
    planner = DailyPlanner(windows_for(daily_reference), SCHEDULE)

    batch = planner.next_due(before_close)
    earlier = planner.next_due(before_close - timedelta(minutes=10).total_seconds() * 1_000_000_000)

    assert len(batch) == 1 and len(earlier) == 1
    assert batch[0].kind is RunKind.AFTER_CLOSE and batch[0].trade_date == DAY
    assert batch[0].at == close_at(daily_reference, "equity_index", DAY, SCHEDULE.after_close_delay)
    assert earlier[0].at > before_close


def test_a_day_outside_the_expiry_month_updates_the_contract_that_is_trading(
    daily_reference: ReferenceData,
) -> None:
    feb_day = date(2026, 2, 10)
    after = close_at(daily_reference, "equity_index", feb_day, -timedelta(minutes=1))

    due = DailyPlanner(windows_for(daily_reference), SCHEDULE).next_due(after)[0]

    assert due.trade_date == feb_day
    assert ("TSTA", "2026-04") in {(item.symbol, item.expiry) for item in due.contracts}
