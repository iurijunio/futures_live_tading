BAR_STORE_WRITE = "bar_store.write"
BAR_STORE_MARK_FINAL = "bar_store.mark_final"
BAR_STORE_BATCH = "bar_store.batch"
BAR_STORE_LAST_TS = "bar_store.last_ts"
BAR_STORE_STATUS = "bar_store.status"
ALERTS_HISTORY_BACKFILL = "alerts.history_backfill"


def bars_m1_subject(symbol: str) -> str:
    return f"bars.m1.{symbol}"
