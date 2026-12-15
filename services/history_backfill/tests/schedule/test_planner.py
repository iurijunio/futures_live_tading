from datetime import date, timedelta
from pathlib import Path

from backfill_support import windows_for
from contracts.reference import ReferenceData
from daily_support import make_shared_close_market
from domain.bars import to_ns
from domain.calendar import session_close
from history_backfill.config import ScheduleConfig
from history_backfill.schedule import DailyPlanner, RunDue

DAY = date(2026, 4, 1)
BOTH_GROUPS = 2
SCHEDULE = ScheduleConfig(timedelta(hours=15))


def close_at(reference: ReferenceData, group: str, day: date, delay: timedelta) -> int:
    close = session_close(day, reference.calendar_groups[group], reference.holidays[group])
    assert close is not None
    return to_ns(close + delay)


def next_two(reference: ReferenceData, after: int) -> tuple[RunDue, ...]:
    planner = DailyPlanner(windows_for(reference), SCHEDULE)
    result: list[RunDue] = []
    for _ in range(2):
        batch = planner.next_due(after)
        assert len(batch) == 1
        result.append(batch[0])
        after = batch[0].at
    return tuple(result)


def due_of(reference: ReferenceData, after: int, group: str) -> RunDue:
    """The first due of `group` after `after`; each call returns only the earliest group's run."""
    planner = DailyPlanner(windows_for(reference), SCHEDULE)
    while True:
        batch = planner.next_due(after)
        match = [item for item in batch if item.group == group]
        if match:
            return match[0]
        after = batch[0].at


def previous_update(reference: ReferenceData) -> int:
    return close_at(reference, "equity_index", DAY - timedelta(days=1), SCHEDULE.update_delay)


def test_one_run_per_session_follows_each_group_close(daily_reference: ReferenceData) -> None:
    dues = next_two(daily_reference, previous_update(daily_reference))

    assert [(item.trade_date, item.group) for item in dues] == [
        (DAY, "metals"),
        (DAY, "equity_index"),
    ]
    assert [item.at for item in dues] == [
        close_at(daily_reference, "metals", DAY, SCHEDULE.update_delay),
        close_at(daily_reference, "equity_index", DAY, SCHEDULE.update_delay),
    ]


def test_listed_contract_and_the_next_one_are_selected(daily_reference: ReferenceData) -> None:
    dues = next_two(daily_reference, previous_update(daily_reference))

    for due in dues:
        expected = {
            "equity_index": [("TSTA", "2026-04"), ("TSTA", "2026-07")],
            "metals": [("TSTB", "2026-04"), ("TSTB", "2027-03")],
        }[due.group]
        found = [(item.symbol, item.expiry) for item in due.contracts]
        assert found[: len(expected)] == expected
        assert len(found) > len(expected)  # later contracts are asked until a cycle is empty


def test_groups_sharing_a_close_both_get_a_run(tmp_path: Path) -> None:
    reference = make_shared_close_market(tmp_path / "market")

    dues = DailyPlanner(windows_for(reference), SCHEDULE).next_due(previous_update(reference))

    assert len(dues) == BOTH_GROUPS
    assert {item.group for item in dues} == {"equity_index", "metals"}
    assert {item.trade_date for item in dues} == {DAY}
    assert {item.at for item in dues} == {
        close_at(reference, group, DAY, SCHEDULE.update_delay) for group in ("equity_index", "metals")
    }


def test_no_run_is_due_before_the_update_delay(daily_reference: ReferenceData) -> None:
    before_update = close_at(
        daily_reference, "equity_index", DAY, SCHEDULE.update_delay - timedelta(minutes=1)
    )
    planner = DailyPlanner(windows_for(daily_reference), SCHEDULE)

    batch = planner.next_due(before_update)

    assert all(item.at > before_update for item in batch)
    assert due_of(daily_reference, before_update, "equity_index").at == close_at(
        daily_reference, "equity_index", DAY, SCHEDULE.update_delay
    )


def test_a_day_outside_the_expiry_month_updates_the_contract_that_is_trading(
    daily_reference: ReferenceData,
) -> None:
    feb_day = date(2026, 2, 10)
    after = close_at(daily_reference, "equity_index", feb_day, -timedelta(minutes=1))

    due = due_of(daily_reference, after, "equity_index")

    assert due.trade_date == feb_day
    assert ("TSTA", "2026-04") in {(item.symbol, item.expiry) for item in due.contracts}


def test_a_day_before_the_previous_expiry_updates_both_contracts(daily_reference: ReferenceData) -> None:
    march_day = date(2026, 3, 10)
    after = close_at(daily_reference, "equity_index", march_day, -timedelta(minutes=1))

    due = due_of(daily_reference, after, "equity_index")

    assert due.trade_date == march_day
    assert {(item.symbol, item.expiry) for item in due.contracts} >= {
        ("TSTA", "2026-04"),
        ("TSTA", "2026-07"),
    }
