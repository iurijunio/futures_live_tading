# Task: AddOn server

## Goal
The NinjaScript AddOn's TCP server: authentication, framing and heartbeats (AC1-AC6).

## Files
- `bridge/ninjatrader/addon/Server/`, `bridge/ninjatrader/addon/Protocol/`.
- `bridge/ninjatrader/README.md` - install, config file (address, port, token), compile.

## Limits
- No orders or account access.
- Protocol exactly as in `packages/contracts`; field names match the fixtures.
- Token comes from a config file outside the repo.

## Done when
- Default address is 127.0.0.1; another address without a token refuses to start.
- A new authenticated client replaces the old one; the send queue is bounded and overflow closes
  the connection without blocking NinjaTrader threads.
- Listener and handlers are released on Terminated, so recompiling works.
- The README lists what must be checked after compiling in NinjaTrader.
