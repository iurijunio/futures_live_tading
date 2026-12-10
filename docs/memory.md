# Project memory

What a new session must know. One line per item, newest last, at most 40 lines in total.
Add with `remember`; when full, prune the oldest or stale lines first.

## Decisions

- Backend: Python 3.13 microservices (uv, Polars); Rust only for measured hot paths; NinjaTrader bridge is a C# NinjaScript AddOn.
- Own lean trading engine; NautilusTrader is a design reference only.
- Bus NATS JetStream; 1-minute bars in Parquet queried with DuckDB; one storage service owns writes.
- Instruments MNQ, MES, MGC; 1-minute bars only; backfill the maximum NT8 gives; CME session 18:00-17:00 ET defines the trading day.
- Strategies are automatic; M1 = history + SIM orders; runs on Windows and Linux (NT8 Windows-only, bridge over network).
- Strategies come later from dataframe_trading exports (sibling folder `../dataframe_trading`); only live runs here.
- Bars: ts UTC bar-open, prices int64 x100 (dataframe_trading scale); NY+6h session clock only in the strategy adapter.
- Reuse from dataframe_trading: signals-only strategy contract + params_schema, resample with closed-bar map, ExecutionProfile, levels, sizing; export package v1 (pacote_mesa).
- Coordinator runs in the main checkout on `main`; feature branches merge into `main` after the owner approves.

- Before writing a later feature's spec, read docs/research/deferred-scenarios.md and dataframe-trading-lessons.md and carry over its items.
- nt-bridge is data only; orders are nt-bridge-orders (before sim-execution). Bars carry symbol + expiry, raw unadjusted prices.
- SIM on the free delayed feed validates services, orders and risk only; strategy performance needs a real-time feed and the live-vs-history check rerun. Stored bars carry a flags column (zero_volume, outlier, corrected).
- bar-store: no manual events table; halts and outages show as market_wide_gap, detected when the same hole appears in every contract of a group. Rewrites of a final day changing more than 5% of its bars are refused and logged; a command forces them.
- bar-store status model per minute and per day from docs/research/bar-store-data-quality.md, accepted by the owner, with halted+exchange_outage merged into market_wide_gap. Session hours per product group are data, never code.
## Lessons
- Commit docs to `main` before `new`: feature worktrees branch from `main`, so docs committed elsewhere are invisible to workers.
- uv is not on PATH; it lives at %APPDATA%/Python/Python313/Scripts/uv.exe. Workers may not commit; the coordinator commits on the feature branch at close.
- NT8: history requested while disconnected returns NoError with partial bars; use LookupPolicy.Provider and check the connection. Details in docs/research/nt8-probe-results.md.
- NT8 history of the still-open trading day is incomplete, and delayed live bars carry ~15% of history volume: store bars from history, refetched after the day closes.
- LSE MNQ differs from NinjaTrader history (0.28% of minutes identical on OHLCV, 1.37x lower volume); external sources only catch gross errors. See docs/research/export-samples-review.md.
