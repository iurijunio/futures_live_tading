# PRD: futures live trading platform

## Vision
A self-hosted platform that trades CME micro futures (MNQ, MES, MGC) automatically. It keeps a
1-minute bar history per instrument, appends new bars every day, and runs strategies live through
NinjaTrader 8. It starts on the free NinjaTrader license (SIM account, delayed data) and must reach a
real account without a rewrite. Strategies are researched and validated in the separate
`dataframe_trading` project; this platform only runs them live.

## Users
- One trader-developer (the owner). Needs strategies validated elsewhere to run unattended on live
  data, with risk limits, on Windows today and on Linux later.
- The owner trades several accounts at once (SIM, real, prop firms such as FTMO Futures), each with
  portfolios and sub-portfolios of strategies. No feature may assume a single account, and no code
  may name an instrument: accounts and instruments are configuration.

## Scope
In: backend microservices, a NinjaTrader 8 bridge, 1-minute bar history, automatic strategy
execution with risk limits, SIM first and a real account later.
Out, for now: frontend (comes after the backend runs and talks only to `api-gateway`; see
`docs/architecture.md`), ticks and order book data, strategy research
and backtesting (they live in `dataframe_trading`), brokers other than NinjaTrader.

## Milestones
- M1: history and SIM orders. Bars flow from NinjaTrader into storage (full backfill plus daily
  append), and the backend can submit, modify and cancel orders on the SIM account.
- M2: automatic trading in SIM. Live bars, strategy runner, risk guard, end to end.
- M3: strategies exported from `dataframe_trading` run here. Then a real account.

## Features
<!-- One line each, in delivery order. The id is the folder under docs/features/. -->
- [x] project-skeleton - uv workspace, shared contracts package, NATS dev setup, lint and tests
- [x] nt-bridge - NinjaScript AddOn that exposes history and live bars over TCP, and recovers from drops
- [x] bar-store - storage service that owns the Parquet files, appends bars idempotently, applies corrections and reports gaps against the CME calendar (holidays included)
- [ ] history-backfill - pulls the maximum 1-minute history NinjaTrader gives; after each session re-downloads the day, corrects bars that differ, fills gaps and records the ones it cannot fill (code done; owner run AC18 pending)
- [ ] nt-bridge-orders - adds orders and positions to the bridge, limited to allowlisted accounts
- [ ] execution - submits, modifies and cancels approved orders on allowlisted accounts; SIM first, real accounts by config
- [ ] service-supervisor - starts every service from one config, restarts the ones that stop, on Windows and Linux
- [ ] live-bars - publishes closed 1-minute bars from the bridge to NATS
- [ ] risk-guard - pre-trade limits, daily loss stop and a kill switch
- [ ] strategy-runner - runs strategies on live bars and sends order intents through the risk guard
- [ ] api-gateway - HTTP and WebSocket API for the frontend: queries, live streams, owner commands; orders go through risk-guard. Must cover the history download: day status from
  `bar_store`, the alerts, and a new query for where the initial load is or why it stopped
  (today only in alerts and logs), plus live progress (days done out of days planned) as a stream. Replaces `scripts/backfill_status.py`.
- [ ] strategy-import - loads strategies exported from `dataframe_trading`
