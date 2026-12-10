# Plan: nt-bridge

## Approach
Confirm how NinjaTrader behaves, then fix the protocol, then build both ends against it. The AddOn
is the server and stays thin: it reads NinjaTrader and sends frames. Recovery, ordering and
deduplication live in the Python client, where CI can test them against a fake bridge.

Three runs, each reviewed and merged before the next:
1. `001-platform-probe`. The owner runs it in NinjaTrader and the spec is corrected if needed.
2. `002-wire-protocol`, then `003-bridge-client`.
3. `004-addon-server`, `005-addon-market-data`, `006-check-script`.

## Files and modules
- `bridge/ninjatrader/probe/` - throwaway AddOn that logs the four unknowns.
- `packages/contracts/src/contracts/bars.py` - bar message v2.
- `packages/contracts/src/contracts/bridge/` - frames, message structs, error codes.
- `packages/contracts/fixtures/bridge/` - one sample JSON per message, read by both sides.
- `packages/bridge_client/` - new package: connection, history, live subscription, recovery, and
  the fake bridge. Imports `contracts` and `domain`. Standard library `asyncio`, no new dependency.
  It is network code, so it fits neither `contracts` nor `domain`; the constitution gets one line
  for it.
- `bridge/ninjatrader/addon/` - the AddOn, split into `Server/`, `Protocol/`, `MarketData/`.
- `bridge/ninjatrader/README.md` - install, configure, compile.
- `scripts/check_bridge.py` - AC21 against the real AddOn.

## Contracts
Owner: `packages/contracts`.
- Frame: 4-byte big-endian length, then UTF-8 JSON, at most 1 MiB.
- Every message has `type` and `protocol_version` (1).
- Client to bridge: `hello` (token), `history_request` (request_id, symbol, expiry, start, end),
  `subscribe` (request_id, symbol, expiry), `unsubscribe`, `heartbeat`.
- Bridge to client: `welcome`, `history_chunk` (at most 1000 bars), `history_end` (request_id,
  count, first_ts, last_ts), `subscribed`, `bar` (bar, close_delay_ms),
  `late_tick` (symbol, expiry, bar_ts), `feed_status` (connection,
  connected, delayed, last_tick_ts), `error` (request_id or null, code, detail), `heartbeat`.
- Error codes: `bad_token`, `bad_version`, `unknown_contract`, `expired_contract`,
  `request_failed`, `request_timeout`, `data_disconnected`, `simulated_feed`, `invalid_bar`.
- Bar v2: `schema_version`, `symbol`, `expiry` ("YYYY-MM"), `ts` (UTC bar open, epoch ns), `open`,
  `high`, `low`, `close` (int64 x100), `volume`, `source` ("live" or "history").
- Heartbeat every 5 s; dead after 15 s.

## Tests
- AC1-AC6, AC15 -> client tests against the fake bridge; AddOn side by `check_bridge.py`.
- AC7-AC10 -> contract and client tests; real data by `check_bridge.py`.
- AC11-AC14, AC18, AC19 -> fake bridge tests for the client; AddOn side by `check_bridge.py`.
- AC16, AC17 -> client tests: bar closing mid-recovery, failed recovery, short recovery, restart.
- AC20 -> `uv run pytest`.
- AC21 -> the owner runs `scripts/check_bridge.py`.

## Risks
- Workers cannot compile or run NinjaScript. The owner compiles in NinjaTrader and sends back errors.
- The probe may contradict the closing rule or what history reports; run 2 waits for it.
