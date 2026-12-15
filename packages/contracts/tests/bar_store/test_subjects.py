from contracts.subjects import (
    BAR_STORE_BATCH,
    BAR_STORE_LAST_TS,
    BAR_STORE_MARK_FINAL,
    BAR_STORE_STATUS,
    BAR_STORE_WRITE,
)


def test_bar_store_subjects() -> None:
    assert BAR_STORE_WRITE == "bar_store.write"
    assert BAR_STORE_MARK_FINAL == "bar_store.mark_final"
    assert BAR_STORE_BATCH == "bar_store.batch"
    assert BAR_STORE_LAST_TS == "bar_store.last_ts"
    assert BAR_STORE_STATUS == "bar_store.status"
