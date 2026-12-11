# Project memory

What a new session must know. One line per item, newest last, at most 40 lines in total.
Add with `remember`; when full, prune the oldest or stale lines first.

## Decisions

- Backend: Python 3.13 microservices (uv, Polars); Rust only for measured hot paths; NinjaTrader bridge is a C# NinjaScript AddOn.
- Own lean trading engine; NautilusTrader is a design reference only.
- Bus NATS JetStream; 1-minute bars in Parquet queried with DuckDB; one storage service owns writes.
- CME only for now (MNQ, MES, MGC); 1-minute bars only; backfill the maximum NT8 gives.
- Strategies are automatic; M1 = history + SIM orders; runs on Windows and Linux (NT8 Windows-only, bridge over network).
- Strategies come later from dataframe_trading exports (sibling folder `../dataframe_trading`); only live runs here.
- Bars: ts UTC bar-open, prices int64 x100 (dataframe_trading scale); NY+6h session clock only in the strategy adapter.
- Reuse from dataframe_trading: signals-only strategy contract + params_schema, resample with closed-bar map, ExecutionProfile, levels, sizing; export package v1 (pacote_mesa).
- Feature branches merge only after the owner approves each merge; the coordinator never merges on its own.
- Before writing a later feature's spec, read docs/research/deferred-scenarios.md and dataframe-trading-lessons.md and carry over its items.
- nt-bridge is data only; orders are nt-bridge-orders (before sim-execution). Bars carry symbol + expiry, raw unadjusted prices.
- SIM on the free delayed feed validates services, orders and risk only; strategy performance needs a real-time feed and the live-vs-history check rerun.
- The owner never researches strategies on irregular days (holidays, early closes, market-wide halts); bar-store marks them so backtests skip them.

- Pending bugfix run after bar-store (owner approved): fix the timing-flaky bridge_client test_echoed_heartbeats_keep_the_connection_open (3 of 11 runs failed), and add a 40-line function check to scripts/check_static.py run by pytest; and move the two bar_store/domain benchmarks (~90 s) behind a `slow` marker excluded from the default pytest run, with a separate CI step for them.
## Lessons
- Commit docs before `new`: the feature worktree starts from the local HEAD of the coordinator's checkout (any branch), so uncommitted docs are invisible to workers.
- Workers may not commit; the coordinator commits on the feature branch at close.
- NT8: history requested while disconnected returns NoError with partial bars; use LookupPolicy.Provider and check the connection. Details in docs/research/nt8-probe-results.md.
- NT8 history of the still-open trading day is incomplete, and delayed live bars carry ~15% of history volume: store bars from history, refetched after the day closes.
- LSE MNQ differs from NinjaTrader history (0.28% of minutes identical on OHLCV, 1.37x lower volume); external sources only catch gross errors. See docs/research/export-samples-review.md.
