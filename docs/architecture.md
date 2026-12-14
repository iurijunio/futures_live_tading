# Architecture

Every service is a long-running process. Services talk only through NATS; the ones that need NinjaTrader
open their own TCP session to the AddOn. A future frontend reaches the system only through the API
gateway, which is one more NATS client.

```mermaid
flowchart LR
  NT8["NinjaTrader 8 AddOn: history, live bars, orders over TCP"]
  HB["history_backfill: loads all history, refetches each closed day"]
  LB["live_bars: publishes each closed 1-minute bar"]
  BS["bar_store: owns the Parquet bar files, marks days final, reports gaps"]
  SR["strategy_runner: runs strategies on live bars, emits order intents"]
  RG["risk_guard: pre-trade limits, daily loss stop, kill switch"]
  EX["sim_execution: submits, modifies, cancels orders"]
  NATS(("NATS bus"))
  API["api_gateway: HTTP and WebSocket over NATS"]
  FE["frontend"]
  NT8 <--> HB
  NT8 <--> LB
  NT8 <--> EX
  HB --> NATS
  LB --> NATS
  NATS <--> BS
  NATS --> SR
  SR --> RG
  RG --> EX
  EX --> NATS
  NATS <--> API
  API <--> FE
```

## Parts

| Part | Kind | State |
|---|---|---|
| `bridge/ninjatrader` | C# AddOn inside NT8 | history and live bars done; orders planned |
| `packages/domain` | rules: instruments, prices, CME calendar | done, grows per feature |
| `packages/contracts` | NATS message formats and subjects | done, grows per feature |
| `packages/bridge_client` | Python client of the AddOn | done |
| `packages/service_kit` | shared runtime helpers (logging, headers) | done |
| `services/bar_store` | service | done |
| `services/history_backfill` | service | code done; real NT8 run (AC18) pending |
| `live_bars`, `risk_guard`, `strategy_runner`, `sim_execution` | services | planned |
| `service_supervisor` | starts, watches and restarts the services | planned |
| `api_gateway`, frontend | HTTP/WebSocket API and UI | planned |

## How the frontend plugs in
- Reads: bar_store already answers status and last-timestamp requests on NATS; alerts are published on
  `alerts.*`. The gateway forwards them.
- Commands: each command the UI needs becomes a NATS request a service answers. The manual backfill
  range is today a CLI (`history_backfill.command`); it gets a NATS subject when the gateway is built.
- Rule from now on: a feature that adds an operator action exposes it as a NATS request, with the CLI
  as a thin client of it.

## Tools, not daily work
- `history_backfill.command`: refetch a date range by hand.
- `scripts/backfill_status.py`: print each day's status from bar_store.
- `scripts/check_bridge.py`: check the AddOn end to end.
