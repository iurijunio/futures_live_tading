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
- bar-store: days are normal or irregular (holiday_closed, early_close, or market_wide_gap: all symbols of a group silent >=15 min); backtests skip irregular days, so the calendar holds dates, not hours. Late opens and short gaps keep a day normal.
- bar-store: bars off the calendar are stored with calendar_mismatch, not rejected. Final-day rewrites over 5% are refused unless forced. Instruments, schedules and expiry rules are data, never code. Full status model in docs/features/004-bar-store/spec.md.
- Project checks: uv run pytest, uv run ruff check ., uv run ruff format --check . (set in .flow/config.json).
## Lessons
- Commit docs before `new`: the feature worktree starts from the local HEAD of the coordinator's checkout (any branch), so uncommitted docs are invisible to workers.
- uv is not on PATH; it lives at %APPDATA%/Python/Python313/Scripts/uv.exe. Workers may not commit; the coordinator commits on the feature branch at close.
- NT8: history requested while disconnected returns NoError with partial bars; use LookupPolicy.Provider and check the connection. Details in docs/research/nt8-probe-results.md.
- NT8 history of the still-open trading day is incomplete, and delayed live bars carry ~15% of history volume: store bars from history, refetched after the day closes.
- LSE MNQ differs from NinjaTrader history (0.28% of minutes identical on OHLCV, 1.37x lower volume); external sources only catch gross errors. See docs/research/export-samples-review.md.
