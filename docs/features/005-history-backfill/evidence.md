# AC18 evidence

Run on 2026-12-14, Windows, NinjaTrader 8 open with the AddOn, local `nats-server` v2.15.3. Result: **fail**.
Logs: `var/ac18/` (not committed).

## What passed
- `check_bridge.py --symbol MNQ --live-seconds 900` stayed connected from 19:16 to about 19:31 UTC while the
  service fetched from 19:20, so two bridge clients worked at once:
  - PASS authentication, chunked_history (1320 bars, 2 chunks), bars_outside_0930_1600_et, session_open_utc,
    last_bar_before_break, live_equals_history (3 live bars).
  - SKIP raw_prices_before_roll and reconnect (manual items).
- Old contract MNQ 2023-09: 8 days written with 1380 bars and marked `final`; `backfill_status.py` shows
  2023-09-01 to 2023-09-12 `final`.

## What failed
1. Every day of the recent contracts (MNQ 2023-12 to 2026-12) came back with 0 bars and `fetch_incomplete`, about
   15 days per contract. The AddOn log shows it answered the same requests with bars (for example MNQ DEC26,
   7641 bars from 2026-12-07). `backfill_status.py` shows MNQ 2026-12 days 2026-12-01 to 2026-12-11 as `no_data`.
2. The AddOn log shows a new client session authenticated before almost every request.
3. With `nats://localhost:4222`, `bar_store`, `history_backfill` and `backfill_status.py` time out: on this
   machine `localhost` resolves to IPv6 first and NATS listens on 127.0.0.1 only. The run used `127.0.0.1` in both
   service config files and `--nats-url` for the script.

The service was stopped after the first final days; it did not finish the initial load.
