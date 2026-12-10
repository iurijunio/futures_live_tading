# Scenarios deferred to later features

Found while reviewing the `nt-bridge` spec. Each one goes into the spec of the feature named here
when that spec is written.

## bar-store
- Find holes inside a day against the CME calendar, including holidays and half days. A minute with
  no trades looks the same as a missing bar until it is downloaded again.
- Append idempotently; when a history bar and a live bar differ, history wins.
- Validate OHLC coherence and duplicate timestamps, flag outliers and zero volume, log every load.
- Atomic writes with rollback, and a single writer.
- Keep unfillable gaps recorded so backtests can skip or flag those days.
- Keep the last stored time per contract and give it to the bridge client as "since" after a restart.

## history-backfill
- Download each day again after the session and the next morning; providers revise past bars.
- Refuse a partial day instead of replacing what is stored.
- Choose the contract to follow, handle rolls, and build any continuous series from raw prices.
- Retry ranges that came back short; an empty reply is not proof there was no trading.

## live-bars
- Alert when the feed says it is connected but no bar arrives while the market is open, for example
  after the PC sleeps.

## strategy-runner and sim-execution: latency
- Send the order before writing anything to storage.
- Drop an entry that is more than 30 s late instead of filling at a stale price.
- Record the delay from the minute turn to the order, and show it.
- Signals use closed bars only; entry is at the open of the next minute, as in the backtest.

## sim-execution and risk-guard
- See `dataframe-trading-lessons.md`: order journal before sending, protect-only on a stale
  snapshot, daily loss lock, kill switch, alerts outside the screen.

## Found while checking nt-bridge on the real platform
- history-backfill: history of the trading day still open is incomplete (the evening part and any
  outage can be missing). Fetch every trading day again after it closes before treating it as final.
- bar-store: a missing interval is not an error from the bridge; compare each stored day with the
  session calendar and mark the gaps.
- live-bars: the platform can report "Connected" while no price arrives (seen after the computer
  slept). Alarm when the market is open and no tick arrives for a configured time.
- history-backfill: on a delayed feed, history asked while a subscription is open can repeat ticks in
  the last minutes (seen: volume 30457 instead of 13515). Only the fetch after the day closes is final.
- live-bars: on the free delayed feed, live bars carry about 15% of the volume that history reports
  for the same minute (1829 vs 12801), with prices off by a few ticks. Build the stored base from
  history, never from live bars, and compare the two again on a real-time feed before trading it.
