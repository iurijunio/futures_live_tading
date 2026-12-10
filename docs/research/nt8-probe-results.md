# NinjaTrader probe results

First run, 2026-12-10 01:04-01:09 BRT, free license, connection named "Simulação".

## Observed
- Data is delayed about 10 minutes (`lag_ms` about 600000). The connection name looks like a
  simulator but carries real delayed prices, so AC19 must identify the simulated feed by provider
  type, not by name.
- NinjaTrader's configured zone is `E. South America Standard Time`. Bar times are close times in
  that zone: the last bar of a session was 18:00 BRT, which is 17:00 ET in summer.
- With `LookupPolicy.Repository` a request reads only the local cache: the current contract came
  back with `NoError` and 0 bars. The AddOn must use `LookupPolicy.Provider`, and `NoError` with no
  bars is not proof there was no trading.
- A request returns whole trading days: bars came back after the requested end. The AddOn must
  filter to `[start, end)`.
- The first tick after subscribing or reconnecting can carry price `-1.7976931348623157E+308`
  (no value). The AddOn must discard it.
- MNQ 09-26 returned 85,867 bars from the local cache, 2026-06-08 to 2026-09-02. The probe took
  the expiry from `Instrument.Expiry`, which was early September, not the real expiry date.

## Second run, with `LookupPolicy.Provider`
- **A request made while disconnected returns `NoError` with partial data**: 68 bars for a three-day
  range that returned 3,454 after reconnecting. The error code says nothing about completeness. The
  AddOn must check the connection before and after a request and reject or flag the reply.
- MNQ 09-26 from the provider: 132,579 bars, oldest 2026-03-13 (asked from 2026-03-01).
- The subscription loaded 1,088 bars but logged no `bar_update`: the probe discarded events whose
  sender was not the `BarsRequest`. The AddOn must not rely on the sender.

## Third run, live subscription
- `BarsRequest.Update` fires on ticks; the sender is a `Bars` object.
- A new bar appears only when a tick of the next minute arrives. Nothing announces that a bar
  closed.
- On the delayed feed, a new subscription started with bars stamped about 10 minutes ahead of the
  tick data time. Ticks were added to the last one until data time passed it; later bars were
  stamped correctly. Cause unknown. Those minutes must come from history.
- Live bar volumes were small (1 to 90 per minute, overnight). Not yet compared with history.

## Still open
- The last bar before the daily break.
- Whether live bars match history fetched later (AC21).
