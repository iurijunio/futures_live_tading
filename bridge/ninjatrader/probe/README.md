# Bridge probe (throwaway)

A NinjaScript AddOn that logs JSON lines to answer the four questions under
"To verify on the real platform first" in `docs/features/002-nt-bridge/spec.md`.
It places no orders, touches no accounts and opens no listener.

## Install and compile

1. Copy `BridgeProbe.cs` to
   `C:\Users\mrRobot\Documents\NinjaTrader 8\bin\Custom\AddOns\BridgeProbe.cs`.
   This user folder exists on this machine (`Core.Globals.UserDataDir`).
2. Open the NinjaScript Editor and press **F5** (compile). Fix any compiler error and repeat.
3. Edit the constants near the top before compiling if the contracts changed:
   `CurrentInstrument` (default `MNQ 12-26`), `ExpiredInstrument` (default `MNQ 09-26`),
   `TradingHoursTemplate` (default `CME US Index Futures ETH`, present in the user template folder).
4. In Control Center, open the **New** menu and the **Bridge probe** submenu. Its four items
   correspond to the numbered probes below.
5. Every event appends one line to
   `C:\Users\mrRobot\Documents\NinjaTrader 8\bridge-probe.jsonl`. Lines are queued to one
   background writer, so NinjaTrader threads never open the file; an I/O failure is printed in
   the NinjaScript Output window as `BridgeProbe log error: ...`. The queue is flushed when the
   AddOn is terminated or Control Center closes.
   Each line carries `event`, `pc_time_utc`, and the request context fields
   `time_zone`, `merge_policy`, `trading_hours`, `lookup_policy` where applicable.
   Every request sets `merge_policy` to `DoNotMerge` and logs it back from the request.
   Times ending in `_local` are in the configured NinjaTrader time zone; times ending in
   `_utc` are converted with that same zone. `lag_ms` is PC time minus the last tick's data time.

Leave the probe running through the probes; connection and delayed-data events are logged as
they happen, whether or not a menu item was clicked.

## 1. When does NinjaTrader close a bar with no further tick?

1. Make sure the data connection is up.
2. Click **1. Subscribe 1-minute MNQ bars**. Check `event=subscribe_result`:
   `error_code` must be `NoError` and `bar_count` should be positive.
3. Let it run through a normal session and through the 17:00 ET break. The interesting
   window is the last minute before the break (16:59 ET) and the following minutes.
4. Read `event=bar_update`: `bar_time_local`, `bar_time_utc`, `bar_index`,
   `last_tick_time_local`, `last_tick_time_utc`, `pc_time_utc` and `lag_ms`.
   `event=market_data_last` shows sampled last-tick updates (at most one every 5 s) with
   `tick_time_local`, `tick_time_utc` and `price`; `bar_update.last_tick_time_*` still comes
   from every tick.
5. Compare the last `bar_update` at 16:59 ET with the last `market_data_last` before it.
   That pair shows whether the bar closed on the next minute boundary, on the last tick,
   or only when the session reopened.

## 2. What does a history request return while disconnected or half loaded?

1. Disconnect the data connection in Control Center, then click
   **2. History: current MNQ**.
2. Read the `event=history`, `probe=history_current` line: `error_code`, `detail`,
   `bar_count`, `first_bar_local`, `first_bar_utc`, `last_bar_local`, `last_bar_utc`,
   `request_from_local`, `request_to_local`, plus `time_zone`, `merge_policy` and
   `trading_hours`. `error_code=local_timeout` means no callback arrived within 30 s;
   the other counts still show the partial repository data, if any.
3. Reconnect and click the same item again. Compare the two lines, and the
   `event=connection_status` lines around them (`status` and `price_status`).
4. A count of zero, or bars that stop well before the requested `request_to_local`,
   is the answer about disconnected or half-loaded history.

## 3. How does delayed data behave on the free license?

1. Run probe 1 first: without its `Instrument.MarketDataUpdate` subscription there is no tick
   time and `lag_ms` is null. Then click **3. Log connection and tick lag**.
2. Read `event=connection_snapshot` (`connection`, `status`, `price_status`) and
   `event=delayed_data_event` (`connection`, `instrument`, `is_reset`, `is_cleared`).
   The latter appears when NinjaTrader reports a delayed-data condition or its clearing.
3. Read `event=tick_snapshot` and `event=market_data_last`: `last_tick_time_local`,
   `last_tick_time_utc`, `pc_time_utc` and `lag_ms` give the observable delay even when
   no delayed-data event fires.
4. Repeat after reconnecting and compare history from probe 2: delayed history is
   visible in `history.first_bar_utc` / `history.last_bar_utc` relative to
   `history.request_to_local`.

## 4. How far back does history go for an expired contract?

1. Click **4. History: expired MNQ**. The requested range is the instrument expiry
   minus six months to the expiry date plus one day, derived from `Instrument.Expiry`.
2. Read the `event=history`, `probe=history_expired` line: `bar_count` is how many bars
   came back and `first_bar_local` / `first_bar_utc` is the oldest one
   (`last_bar_local` / `last_bar_utc` is the newest). `request_from_local` and
   `request_to_local` show what was asked for; `error_code` and `detail` show failures.
3. `probe_error` with `detail=expired instrument or its expiry not found` means the
   contract name or its expiry needs editing at the top of `BridgeProbe.cs`.

## Verification status

The member names and signatures used here were checked against the installed NinjaTrader 8
assemblies (`NinjaTrader.Core.dll` 8.1.9.0, `NinjaTrader.Gui.dll`) and the owner's existing
`bin\Custom\AddOns` scripts: `BarsRequest` constructor and `Request` callback,
`BarsRequest.MergePolicy` / `LookupPolicy` / `TradingHours`, `BarsRequest.Update`
(`EventHandler<BarsUpdateEventArgs>`, subscribed before `Request()` and removed before
`Dispose()`), `BarsUpdateEventArgs.BarsSeries`, `Instrument.MarketDataUpdate`, the static `Connection.ConnectionStatusUpdate` and
`Connection.DelayedDataEventHandler` events, `Core.Globals.UserDataDir` and
`Core.Globals.GeneralOptions.TimeZoneInfo`, and the `AddOnBase` Control Center menu pattern.
The file also compiles cleanly with the installed Roslyn compiler against those assemblies.

These cannot be verified without compiling and running inside NinjaTrader, so F5 is the test:

- Whether this NinjaScript compiler accepts a file containing the AddOn plus its helper types,
  and whether the Control Center item name `ControlCenterMenuItemNew` resolves on this build.
- Whether `BarsRequest.Update` fires at each 1-minute bar update for a `DoNotMerge`,
  `MarketDataType.Last` request, and how `BarsUpdateEventArgs.MaxIndex` behaves on a reset.
- Whether `TradingHours.Get("CME US Index Futures ETH")` resolves on the owner's profile
  (the template file and its `<Name>` were checked on disk).
- Whether `Instrument.GetInstrument("MNQ 09-26")` resolves an expired contract and returns a
  usable `Instrument.Expiry`.
- Whether a disconnected `BarsRequest.Request` always calls back, its `ErrorCode`, and how
  much of a partially loaded repository `BarsRequest.Bars` exposes.
- The exact meaning of `DelayedDataArgs.IsReset` / `IsCleared`, and whether
  `MarketDataEventArgs.Time` is exchange time or configured-zone time. Both are logged raw
  so the answer can be read rather than guessed.
