# Task: platform probe

## Goal
A throwaway NinjaScript AddOn, plus a guide, that lets the owner answer the four questions in
"To verify on the real platform first" of `docs/features/002-nt-bridge/spec.md`.

## Files
- `bridge/ninjatrader/probe/BridgeProbe.cs` - AddOn that writes JSON lines to a log file in the
  NinjaTrader user folder.
- `bridge/ninjatrader/probe/README.md` - where to copy it, how to compile (F5), what to do for each
  question and what to look for in the log.

It must log:
1. For a subscribed 1-minute series: each bar update with bar time, data time of the last tick and
   PC time, including the last minute before the 17:00 ET break.
2. A history request made while disconnected, and one made right after reconnecting: error code,
   bar count, first and last bar.
3. Whether the data connection is delayed, and the difference between last tick time and PC time.
4. For an expired MNQ contract: how many bars come back and the oldest one.
Also log the configured time zone, merge policy and trading hours template used by each request,
and set merge policy to do-not-merge on the request.

## Limits
- No orders, no account access, no network listener.
- No change to Python code.

## Done when
- The code uses only NinjaScript APIs available in NinjaTrader 8, and the README says which ones
  could not be verified without compiling.
- Each of the four questions has numbered steps and the log field that answers it.
