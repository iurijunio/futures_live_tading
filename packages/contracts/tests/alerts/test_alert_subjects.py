from contracts.subjects import ALERTS_HISTORY_BACKFILL


def test_alert_subject() -> None:
    assert ALERTS_HISTORY_BACKFILL == "alerts.history_backfill"
