# Architecture

Each service is a long-running process. Services never call each other: they exchange messages on
NATS. Three services also open their own TCP session to the NinjaTrader AddOn. The frontend talks
only to the API gateway.

```mermaid
flowchart LR
  NT8["NinjaTrader 8 AddOn: history, live bars, orders and positions"]
  HB["history_backfill: loads all history, refetches each closed day"]
  LB["live_bars: publishes each closed 1-minute bar"]
  EX["execution: sends approved orders to allowlisted accounts, reports fills and positions"]
  NATS(("NATS bus"))
  BS["bar_store: only writer of the bar files, marks days final, reports gaps"]
  SR["strategy_runner: runs strategies on live bars, emits order intents"]
  RG["risk_guard: approves or rejects every order, daily loss stop, kill switch"]
  API["api_gateway: HTTP and WebSocket for the frontend"]
  FE["frontend"]
  NT8 <-->|TCP| HB
  NT8 <-->|TCP| LB
  NT8 <-->|TCP| EX
  HB <--> NATS
  LB --> NATS
  EX <--> NATS
  BS <--> NATS
  SR <--> NATS
  RG <--> NATS
  API <--> NATS
  FE <--> API
```

## Path of an order
1. `strategy_runner`, or the owner through the API, publishes an order intent.
2. `risk_guard` checks limits, the daily loss and the kill switch, then approves or rejects it.
3. `execution` sends only approved orders, and only to accounts in the allowlist. It works the same
   for SIM and real accounts; SIM is only where it starts.
4. Fills and positions go back on NATS; `risk_guard` uses them for the daily loss stop.

## Parts

| Part | What it is | State |
|---|---|---|
| `bridge/ninjatrader` | AddOn inside NinjaTrader 8 | history and live bars done; orders next |
| `packages/domain` | rules: instruments, prices, CME calendar | done, grows with each feature |
| `packages/contracts` | NATS message formats and subjects | done, grows with each feature |
| `packages/bridge_client` | Python client of the AddOn | done |
| `packages/service_kit` | JSON-line logging shared by services | done |
| `services/bar_store` | service | done |
| `services/history_backfill` | service | code done; real NinjaTrader run (AC18) pending |
| `live_bars`, `execution`, `risk_guard`, `strategy_runner` | services | planned |
| service supervisor | starts the services and restarts the ones that stop | planned |
| `api_gateway`, frontend | API and screen | planned |

## What talks on NATS today
- `history_backfill` asks `bar_store` to write bars, mark days final and report day status. This is
  the only request and reply pair built so far.
- `history_backfill` publishes alerts on `alerts.history_backfill`. Nothing keeps them yet: a reader
  that is offline misses them.

## How the frontend plugs in
- Queries, such as day status, are requests the gateway forwards to a service.
- Live data, such as bars, alerts, orders and positions, are subscriptions the gateway relays over
  WebSocket.
- Owner commands become NATS requests. A command that runs for minutes, such as a backfill range,
  answers with a job id and then publishes its progress.
- Orders from the frontend go to `risk_guard` like any other order intent, never straight to
  `execution`.

## Owner tools
- `history_backfill.command`: refetch a date range by hand. With `--force` it is also the fix after a
  `final_day_guard` alert, so it is an operator action, not only diagnosis. Today it is a separate
  process with its own connections; serving it through the gateway needs its own task.
- `scripts/backfill_status.py`: print each day's status from `bar_store`.
- `scripts/check_bridge.py`: check the AddOn end to end.

## Open decisions
Recorded in `docs/research/architecture-review-713a018.md`. The owner decides them when the
`nt-bridge-orders` and `execution` specs are written: NATS and gateway security, whether `--force`
and manual orders may come from the screen, OS service manager or own supervisor, and whether alerts
and order events are kept in JetStream.
