# Spec: nt-bridge

## Why
NinjaTrader 8 has no public API for an external backend. Bars have to come out of an AddOn running
inside it, and the data base that backtests and strategies depend on starts there. A wrong or missing
bar that nobody is told about is the worst failure.

## What
- A NinjaScript AddOn in `bridge/ninjatrader/` listens on TCP. The backend connects to it, locally
  today and over the LAN once the services run on Linux.
- The protocol is length-prefixed JSON with a version number, defined once in `packages/contracts`.
- Through it the backend can fetch 1-minute history for one contract (for example MNQ March 2027)
  and subscribe to its closed 1-minute bars.
- Both sides notice a dead connection. The client reconnects on its own and recovers missed bars.
- A shared Python client lets any service use the bridge. A fake bridge lets its tests run in CI
  without NinjaTrader, and a script in `scripts/` checks the same behaviour against the real AddOn.

## Bar rules
- A bar and a request identify the contract: symbol and expiry. The bar message changes to carry it.
- Prices are the contract's own traded prices (Last), never merged or back-adjusted, whatever the
  NinjaTrader settings say.
- Bars use the full electronic session (ETH) trading hours of each instrument.
- `ts` is the bar open time in UTC: NinjaTrader's close time, converted from its configured time
  zone, minus one minute. This conversion happens in one place.
- Prices are int64 x100, rounded to the nearest value. A price off the tick grid or an incoherent
  OHLC is a typed error.
- Each bar says whether it came from the live stream or from history.
- Latency is minimal. A bar is closed and sent as soon as a tick of a later minute arrives, or 1 s
  (configurable) after data time passes its end, whichever comes first. So a quiet minute, or the
  last bar before the daily break, does not wait for the next trade.
- Data time is the last tick's time plus the time elapsed since it arrived, measured with a
  monotonic clock. The PC's wall clock never decides this, so delayed data works the same as
  real-time data.
- A closed bar is never invented, interpolated or sent while still forming. A bar whose close time
  is ahead of the last tick's data time is still forming.
- A price with no value (NinjaTrader sends the lowest possible number) is discarded.
- History is downloaded from the provider, not only the local cache, and cut to the requested range,
  since NinjaTrader returns whole trading days.

## Acceptance criteria

Connection
- AC1: When a client connects with the right token and protocol version, the bridge accepts it. A
  wrong token or version gets a typed error and the connection closes.
- AC2: When no listen address is configured, the bridge accepts connections from `127.0.0.1` only.
  It refuses to listen on any other address without a token.
- AC3: When a second client authenticates, it replaces the first one.
- AC4: When the client disconnects, or the AddOn is recompiled or NinjaTrader restarts, a new
  connection works and each bar still arrives once.
- AC5: When no heartbeat arrives for three intervals, each side closes the connection. Heartbeats
  do not depend on market data, so a quiet market or a weekend keeps the connection open.
- AC6: When the client reads too slowly and the bridge's send queue fills, the bridge closes the
  connection. It never drops single messages and never blocks NinjaTrader.

History
- AC7: When history is requested for a contract and a range `[start, end)` of open times, the bridge
  returns the closed bars in time order. The forming bar is never included.
- AC8: When a reply is large, it arrives in chunks tagged with the request id, ending with a marker
  that carries the total count. A transfer without the marker, or with another count, has failed.
- AC9: When history is returned, the reply states the requested range, the first and last bar and
  the count. It does not claim the range has no holes. If the data connection is down before or
  after the request, the reply is a typed error, even though NinjaTrader reports success with part
  of the bars.
- AC10: When a request fails, times out, or names an unknown contract, the reply is a typed error.
  A range with no bars, such as a weekend, is a successful empty reply.

Live bars
- AC11: When a subscribed bar closes, the client receives it once.
- AC12: When the last minute before the daily break ends, its bar arrives without waiting for the
  session to reopen.
- AC13: When a minute was not observed from its start (new subscription or feed returning), it is
  not sent as a live bar; it is fetched from history.
- AC14: When the contract is expired or unknown, subscribing returns a typed error.
- AC22: When a tick of the next minute arrives, the closed bar is sent immediately, without waiting
  for the 1 s tolerance. With no tick, it is sent 1 s after data time passes the minute.
- AC23: When a live bar is sent, it carries how long after its end it was sent. When a tick arrives
  for a bar already sent, the client is told which bar; history later gives its final values.

Recovery and status
- AC15: When the connection drops, the client reconnects with increasing delays and restores its
  subscriptions.
- AC16: When the caller subscribes with a "since" time, or the client recovers from a drop, missed
  bars are fetched and merged with the live ones, delivered in order and without duplicates. After a
  process restart the caller provides that time.
- AC17: When recovery fails or comes back short, the client retries, then reports the gap with its
  range before delivering later bars.
- AC18: When the price feed is lost or returns, the client is told, with the connection name,
  whether it is real-time or delayed, and the time of the last tick. A client that connects later
  gets the current status.
- AC19: When NinjaTrader is on the Simulated Data Feed or Playback, the bridge refuses to serve
  bars. It tells them apart by provider type, not by the connection's name.

Proof
- AC20: When `uv run pytest` runs on Windows or Linux without NinjaTrader, the protocol, client and
  fake bridge tests pass, including a bar closing during recovery and a recovery that fails. Sample
  frames in the repo are shared by the Python and C# sides.
- AC21: When the check script runs against NinjaTrader, it proves: authentication; chunked history;
  raw prices on a range before a contract roll; bars outside 09:30-16:00 ET; the first bar after the
  18:00 ET open at 22:00 UTC in summer or 23:00 UTC in winter, with NinjaTrader set to a non-ET
  zone; the last bar before the break; reconnect after NinjaTrader disconnects; and live bars equal
  to the history fetched afterwards, listing any difference. The owner runs it.

## Platform behaviour
Measured on 2026-12-10, details in `docs/research/nt8-probe-results.md`. The daily break was not
observed; AC21 covers it.

## Out of scope
- Orders, positions and accounts (`nt-bridge-orders`). This feature has no code that can trade.
- Publishing bars to NATS and alerting on a stalled feed (`live-bars`).
- Storing bars, finding gaps against the CME calendar and holidays (`bar-store`).
- Contract rolls, continuous series, scheduled downloads and the end-of-day check
  (`history-backfill`).
- Ticks and order book.
- TLS.
