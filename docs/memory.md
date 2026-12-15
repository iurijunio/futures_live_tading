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
- nt-bridge is data only; orders are nt-bridge-orders (before execution). Bars carry symbol + expiry, raw unadjusted prices.
- SIM on the free delayed feed validates services, orders and risk only; strategy performance needs a real-time feed and the live-vs-history check rerun.
- The owner never researches strategies on irregular days (holidays, early closes, market-wide halts); bar-store marks them so backtests skip them.

- history-backfill: every registry contract from its first minute, raw per contract, newest first; continuous series/rolls are a later feature.
- history-backfill: own schedule, one daily run per calendar group's session after `schedule.update_delay_hours` (mark final), no fixed clock time; failed days are refetched from `bar_store.status`; retry short/empty/disconnected with backoff, never final; 5% guard refusal = log + NATS alert event, no auto force; halted day with no other holes is complete; reaches NT8 via bridge_client TCP; resumes from bar_store.status, no own state.
- Each service that needs NT8 connects directly with bridge_client (AddOn allows 32 sessions); no NT8 proxy service unless NT8 must be network-isolated.
- Code two services share goes to packages/service_kit (runtime helpers), contracts (formats) or domain (rules, constants); never a copy per service.
- history-backfill: branch merges into main only at the end of the feature (owner, 2026-12-13)
- Frontend talks only to api_gateway (owner kept 713a018, 2026-12-14). From nt-bridge-orders on, each spec names the NATS subjects of its owner actions and events; (the 005 manual command was removed on 2026-12-14). Security and JetStream are open owner decisions (docs/architecture.md).
- No mock-shaped names: execution serves SIM and real accounts alike; SIM is configuration, not a separate service (owner, 2026-12-14).
- Reply to the owner in Portuguese, plain and short, even right after long English output (owner, 2026-12-14).
- Data comparisons and bulk reading go to a cheap agent; the coordinator gets only the summary (owner, 2026-12-15).
- Days NinjaTrader does not return after the automatic retries are accepted; never ask the owner to check or reload data in NT8 by hand (owner, 2026-12-15).
- Target hardware is in the constitution (Resource use); no Linux or phone test for now, do not propose it as a next step (owner, 2026-12-15).
## Lessons
- Commit docs before `new`: the feature worktree starts from the local HEAD of the coordinator's checkout (any branch), so uncommitted docs are invisible to workers.
- Workers may not commit; the coordinator commits on the feature branch at close.
- NT8: history requested while disconnected returns NoError with partial bars; use LookupPolicy.Provider and check the connection. Details in docs/research/nt8-probe-results.md.
- NT8 history of the still-open trading day is incomplete, and delayed live bars carry ~15% of history volume: store bars from history, refetched after the day closes.
- LSE MNQ differs from NinjaTrader history (0.28% of minutes identical on OHLCV, 1.37x lower volume); external sources only catch gross errors. See docs/research/export-samples-review.md.
- A pass without EVIDENCE stops the run: tell the owner and ask; never verify yourself, close or commit in its place.
- In an Orca worktree .flow/handoff.md and bugfix-session.json are absent (gitignored): read them from the first entry of git worktree list.
